import json
from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.http import JsonResponse
from django.test import override_settings

import pytest
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.renderers import BaseRenderer, BrowsableAPIRenderer, JSONRenderer, StaticHTMLRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView, exception_handler

from apibase.drf_preconditions import etag_header, expected_version, precondition_exception_response
from apibase.preconditions import EntityVersionConflict
from apibase.renderers import CsvRenderer, PdfRenderer, TsvRenderer

urlpatterns: list[Any] = []


class UpdateInput(serializers.Serializer):
    unrelated_input = serializers.BooleanField(required=False)


class UpdateView(APIView):
    authentication_classes = []
    problem_type_uri = "https://example.com/problems/update-failed"
    problem_title = "Update failed"
    include_requested_version = False

    def get_exception_handler(self) -> Callable[[Exception, dict[str, Any]], Response | JsonResponse | None]:
        return self.handle_precondition_exception

    def handle_precondition_exception(self, exc: Exception, context: dict[str, Any]) -> Response | JsonResponse | None:
        problem = {
            "type_uri": self.problem_type_uri,
            "title": self.problem_title,
            "trace_id": "0123456789abcdef0123456789abcdef",
        }
        if self.include_requested_version and isinstance(exc, EntityVersionConflict):
            problem["detail"] = f"Requested version: {exc.expected}. Current version: {exc.actual}."
        response = precondition_exception_response(exc, context, **problem)
        return response if response is not None else exception_handler(exc, context)

    def patch(self, request: Request) -> Response:
        expected = expected_version(request, field="version")
        serializer = UpdateInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data.get("unrelated_input"):
            raise ValidationError("Unrelated validation failure")
        if not expected.matches(2):
            raise EntityVersionConflict(expected=expected, actual=2)
        return Response({"version": 3}, headers=etag_header(3))


@pytest.mark.parametrize(
    ("headers", "data", "status", "pointer"),
    [
        ({}, {}, 428, None),
        ({"If-Match": "2"}, {}, 400, None),
        ({"If-Match": '"2"'}, {"version": 2}, 400, "#/version"),
        ({"If-Match": 'W/"2", "1"'}, {}, 412, None),
    ],
)
def test_precondition_failures_are_problem_details(
    headers: dict[str, str], data: dict[str, int], status: int, pointer: str | None
) -> None:
    request = APIRequestFactory().patch("/example/", data, format="json", headers=headers)
    response = UpdateView.as_view()(request)
    response.render()
    body = json.loads(response.content)

    assert response.status_code == status
    assert response["Content-Type"] == "application/problem+json"
    assert body["type"] == UpdateView.problem_type_uri
    assert body["title"] == UpdateView.problem_title
    assert body["status"] == status
    assert body["trace_id"] == "0123456789abcdef0123456789abcdef"
    if status != 400:
        assert "errors" not in body
    else:
        error = {"detail": body["detail"]}
        if pointer is not None:
            error["pointer"] = pointer
        assert body["errors"] == [error]


@pytest.mark.parametrize("value", ["*", '"1", "2"', '"2"'])
def test_accepted_preconditions_emit_the_new_etag(value: str) -> None:
    request = APIRequestFactory().patch("/example/", {}, format="json", headers={"If-Match": value})
    response = UpdateView.as_view()(request)
    assert response.status_code == 200
    assert response["ETag"] == '"3"'


def test_unrelated_validation_error_uses_drf_handling() -> None:
    request = APIRequestFactory().patch(
        "/example/", {"unrelated_input": True}, format="json", headers={"If-Match": '"2"'}
    )
    response = UpdateView.as_view()(request)
    response.render()
    assert response.status_code == 400
    assert response["Content-Type"] == "application/json"
    assert json.loads(response.content) == ["Unrelated validation failure"]


@pytest.mark.parametrize(
    ("renderer", "media_type"),
    [(StaticHTMLRenderer, "text/html"), (BrowsableAPIRenderer, "text/html"), (CsvRenderer, "text/csv")],
)
@override_settings(
    ROOT_URLCONF=__name__,
    TEMPLATES=[{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True}],
)
def test_error_response_preserves_non_json_renderer_media_type(renderer: type[BaseRenderer], media_type: str) -> None:
    request = APIRequestFactory().patch("/example/", {}, format="json", headers={"Accept": media_type})
    with override_settings(INSTALLED_APPS=[*settings.INSTALLED_APPS, "rest_framework"]):
        response = UpdateView.as_view(renderer_classes=[JSONRenderer, renderer])(request)
        response.render()
    assert response.status_code == 428
    assert response["Content-Type"].split(";")[0] == media_type


@pytest.mark.parametrize("renderer", [PdfRenderer, TsvRenderer])
def test_download_renderers_receive_json_precondition_errors(renderer: type[BaseRenderer]) -> None:
    request = APIRequestFactory().patch("/example/", {}, format="json", headers={"Accept": renderer.media_type})
    response = UpdateView.as_view(renderer_classes=[renderer])(request)
    if isinstance(response, Response):
        response.render()
    assert response.status_code == 428
    assert response["Content-Type"] == "application/problem+json"
    assert json.loads(response.content)["status"] == 428


@pytest.mark.parametrize("payload", ["null", "42", "true"])
def test_invalid_body_reaches_the_serializer(payload: str) -> None:
    request = APIRequestFactory().patch(
        "/example/", payload, content_type="application/json", headers={"If-Match": '"2"'}
    )
    response = UpdateView.as_view()(request)
    response.render()
    assert response.status_code == 400
    assert response["Content-Type"] == "application/json"


def test_conflict_detail_can_include_the_requested_and_current_versions() -> None:
    request = APIRequestFactory().patch("/example/", {}, format="json", headers={"If-Match": 'W/"1"'})
    response = UpdateView.as_view(include_requested_version=True)(request)
    response.render()
    assert response.status_code == 412
    assert json.loads(response.content)["detail"] == 'Requested version: W/"1". Current version: 2.'
