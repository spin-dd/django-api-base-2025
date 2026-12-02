from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from logging import getLogger
from pathlib import Path
from typing import Any, TypeVar

from django.contrib.auth.models import Permission
from django.db import models as django_models, router, transaction
from django.http import Http404
from django.utils.functional import cached_property
from django.views import static

from rest_framework import decorators, serializers, status, viewsets
from rest_framework.request import Request, clone_request
from rest_framework.response import Response
from rest_framework.utils import html

from . import paginations, permissions, storages, utils
from ._spectacular import OpenApiParameter, OpenApiTypes, extend_schema
from .settings import apibase_settings

_M = TypeVar("_M", bound=django_models.Model)


logger = getLogger()


def _row_request(request: Request, data: Any) -> Request:
    """Keep authentication and metadata while exposing one batch row to permissions."""
    row_request = clone_request(request, request.method)
    row_request._full_data = data
    return row_request


def _extend_batch_schema(
    method: str, response_status: int
) -> Callable[[Callable[..., Response]], Callable[..., Response]]:
    def decorate(action: Callable[..., Response]) -> Callable[..., Response]:
        action = extend_schema(methods=[method])(action)
        action_kwargs = getattr(action, "kwargs", {})
        schema_class = action_kwargs.get("schema")
        if schema_class is None:
            return action

        class BatchSchema(schema_class):
            def get_request_serializer(self) -> Any:
                if self.method == method:
                    return self.view.get_serializer(many=True, partial=method == "PATCH")
                return super().get_request_serializer()

            def get_response_serializers(self) -> Any:
                if self.method == method:
                    serializer = self.view.get_serializer(many=True).child
                    component = self.resolve_serializer(serializer, "response")
                    return {
                        response_status: {
                            "type": "array",
                            "items": component.ref if component else {"type": "object"},
                        }
                    }
                return super().get_response_serializers()

        action_kwargs["schema"] = BatchSchema
        return action

    return decorate


class ViewSetMixin:
    @classmethod
    def permissions(cls):
        return [
            Permission.objects.filter(
                **dict(zip(("content_type__app_label", "codename"), p.PERM_CODE.split("."), strict=True))
            ).first()
            for p in cls.permission_classes
            if issubclass(p, permissions.Permission) and p.PERM_CODE
        ]

    @property
    def is_safe_method(self):
        return permissions.is_safe_method(self.request)


def static_serve(request, path, name=None, document_root="/"):
    response = static.serve(request, path, document_root=document_root)
    if name:
        response["Content-Disposition"] = utils.to_content_disposition(name)
    return response


class DownloadMixin:
    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="field",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description="FileField name to download",
            )
        ],
        responses={200: bytes},
    )
    @decorators.action(methods=["get"], detail=True, url_path="(?P<field>[^/.]+)/download")
    def download_filefield(self, request, pk, format=None, field=None):
        """download FileField file"""
        instance = self.get_object()
        return self.response_field_data(request, instance, field, format=format)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="field",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description="FileField name to download",
            ),
            OpenApiParameter(
                name="name",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description="File path in storage",
            ),
        ],
        responses={200: bytes},
    )
    @decorators.action(
        methods=["get"],
        detail=False,
        url_path=rf"{apibase_settings.STORAGE_PREFIX}/?(?P<field>[^/\d]+)/(?P<name>.+)",
    )
    def download_filefield_storage(self, request, field=None, name=None, format=None):
        path = f"{name}.{format}" if format else name
        instance = storages.LocalPathResolver.find(self.queryset.model, field, path)
        return self.response_field_data(request, instance, field, format=format)

    def response_field_data(self, request, instance, field, format=None):
        try:
            field = getattr(instance, field, None)
            disposition = utils.to_content_disposition(self.get_download_filefield_name(instance, field))
        except Exception as e:
            logger.error(f"DownloadMixin.response_field_data:{e}")
            raise Http404

        res = self.create_download_filefield_response(request, instance, field, format=format)
        res["Content-Disposition"] = disposition
        return res

    def create_download_filefield_response(self, request, instance, field, format=None):
        return static.serve(
            request,
            field.path,
            document_root="/",
        )

    def get_download_filefield_name(self, instance, field):
        name = str(instance)
        ext = Path(field.path).suffix
        return f"{field.field.verbose_name}.{name}{ext}"


class BaseModelViewSet(viewsets.ModelViewSet[_M], ViewSetMixin, DownloadMixin):
    pagination_class = paginations.Pagination
    fields_query = None

    def check_permissions(self, request: Request) -> None:
        """Check request permissions with the same row-shaped data as a single update."""
        if self.action == "batch_update":
            data = request.data
            if html.is_html_input(data):
                data = html.parse_html_list(data, default=[])
            if isinstance(data, list):
                for row in data or [{}]:
                    super().check_permissions(_row_request(request, row if isinstance(row, dict) else {}))
                return
        super().check_permissions(request)

    @_extend_batch_schema("POST", status.HTTP_201_CREATED)
    @decorators.action(methods=["post"], detail=False)
    def batch_create(self, request, *args, **kwargs):
        if request.method == "GET":
            return self.list(request)
        return self.create(request, many=True)

    @_extend_batch_schema("PATCH", status.HTTP_200_OK)
    @decorators.action(methods=["patch", "get"], detail=False)
    def batch_update(self, request):
        if request.method == "GET":
            return self.list(request)
        return self.update(request, pk=None, many=True, partial=True)

    def update(self, request, *args, **kwargs):
        """(override)"""
        many = kwargs.pop("many", False)
        if many:
            return self.update_batch(request, *args, **kwargs)
        return super().update(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        """(override)"""
        many = kwargs.pop("many", False)
        if many:
            return self.create_batch(request, *args, **kwargs)
        return super().create(request, *args, **kwargs)

    def update_batch(self, request: Any, *args: Any, **kwargs: Any) -> Response:
        partial = kwargs.pop("partial", False)
        queryset = self.filter_queryset(self.get_queryset())
        data = request.data
        if html.is_html_input(data):
            data = html.parse_html_list(data, default=[])
        # Serializers may pop nested input during validation. Preserve all row
        # input for permissions without trying to copy uploaded file handles.
        file_memo = {id(file): file for _, files in request.FILES.lists() for file in files}
        original_data = deepcopy(data, file_memo)
        with transaction.atomic(using=router.db_for_write(queryset.model)):
            serializer = self.get_serializer(
                queryset,
                data=request.data,
                many=True,
                partial=partial,
            )
            serializer.is_valid(raise_exception=True)
            id_attr = getattr(serializer.child.Meta, "update_lookup_field", "id")
            id_field = serializer.child.fields[id_attr]
            identified = [(id_field.to_internal_value(id_field.get_value(raw)), raw) for raw in original_data]
            instances = {
                getattr(instance, id_attr): instance
                for instance in queryset.filter(**{f"{id_attr}__in": [key for key, _ in identified]})
            }
            for key, raw in identified:
                if key not in instances:
                    raise serializers.ValidationError("Could not find all objects to update.")
                self.check_object_permissions(_row_request(request, raw), instances[key])
            self.perform_update(serializer)
            return Response(serializer.data)

    def create_batch(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data, many=True)
        with transaction.atomic(using=router.db_for_write(serializer.child.Meta.model)):
            serializer.is_valid(raise_exception=True)
            self.perform_create(serializer)
            headers = self.get_success_headers(serializer.data)
            return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def paginate_queryset(self, queryset):
        """(override)"""
        # dirty coding for CSV rendering
        if self.request.META.get("HTTP_ACCEPT", None) == "text/csv":
            return None
        return super().paginate_queryset(queryset)

    def get_serializer(self, *args, **kwargs):
        """(override)"""
        ser = super().get_serializer(*args, **kwargs)

        if isinstance(ser, serializers.ListSerializer):
            self._fields = ser.child.fields
        else:
            self._fields = ser.fields
        return ser

    @cached_property
    def label_map(self):
        fields = getattr(self, "_fields", {})
        return {name: f.label for name, f in fields.items()}

    def get_renderer_context(self):
        """(override)"""
        fields_query = getattr(self, "fields_query", None)

        context = super().get_renderer_context()
        if not fields_query:
            return context

        if self.request.META.get("HTTP_ACCEPT", "").startswith("text/csv"):
            if self.request.encoding is None or self.request.encoding == "utf-8":
                context["encoding"] = "utf-8-sig"
            else:
                context["encoding"] = self.request.encoding

        # dirty  coding header(list) and lable(dict)
        context["header"] = self.request.GET[fields_query].split(",") if fields_query in self.request.GET else None

        context["labels"] = (
            {i: self.label_map.get(i, i) for i in context["header"]} if context["header"] else self.label_map
        )

        return context
