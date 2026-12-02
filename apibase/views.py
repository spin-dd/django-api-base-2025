from collections.abc import Callable, Sequence
from typing import Any, cast

from django.http import HttpResponse

from graphene_django import settings, views
from rest_framework.authentication import BaseAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import BasePermission, IsAuthenticated, OperandHolder, SingleOperandHolder
from rest_framework.request import Request
from rest_framework.settings import api_settings

# graphql-core v3 compatibility
try:
    from graphql import print_schema  # graphql-core v3
except ImportError:
    from graphql.utils import schema_printer  # graphql-core v2

    print_schema = schema_printer.print_schema

_PermissionClass = type[BasePermission] | OperandHolder | SingleOperandHolder


def _decorate(
    view: Callable[..., HttpResponse],
    authenticators: Sequence[type[BaseAuthentication]] | None = None,
    permissions: Sequence[_PermissionClass] = (IsAuthenticated,),
) -> Callable[..., HttpResponse]:
    if authenticators is None:
        authenticators = cast(Sequence[type[BaseAuthentication]], api_settings.DEFAULT_AUTHENTICATION_CLASSES)
    view = permission_classes(permissions)(view)
    view = authentication_classes(authenticators)(view)
    return api_view(["GET", "POST"])(view)


class DRFAuthenticatedGraphQLView(views.GraphQLView):
    """Run DRF authentication and permissions before passing the request to Graphene."""

    authentication_classes: Sequence[type[BaseAuthentication]] | None = None
    permission_classes: Sequence[_PermissionClass] = (IsAuthenticated,)

    def parse_body(self, request: Any) -> Any:
        if isinstance(request, Request):
            return request.data
        return super().parse_body(request)

    @classmethod
    def as_view(cls, *args: Any, **kwargs: Any) -> Callable[..., HttpResponse]:
        authenticators = kwargs.pop("authentication_classes", cls.authentication_classes)
        permissions = kwargs.pop("permission_classes", cls.permission_classes)
        return _decorate(super().as_view(*args, **kwargs), authenticators, permissions)


# Backward compatibility alias
DRFGraphQLView = DRFAuthenticatedGraphQLView


@_decorate
def sdl(request: Request) -> HttpResponse:
    """GraphQL Schema Definition Language (SDL)."""
    schema_str = print_schema(settings.graphene_settings.SCHEMA.graphql_schema)
    return HttpResponse(schema_str, content_type="text/plain")
