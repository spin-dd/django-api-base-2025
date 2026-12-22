import json
from collections.abc import Callable
from typing import Any

from django.test import override_settings

import pytest
from rest_framework.exceptions import ValidationError
from rest_framework.renderers import StaticHTMLRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView, exception_handler

from apibase.drf_preconditions import etag_header, expected_version, precondition_exception_response
from apibase.preconditions import EntityVersionConflict


class UpdateView(APIView):
    authentication_classes = []
    problem_type_uri = "https://example.com/problems/update-failed"
    problem_title = "Update failed"

    def get_exception_handler(self) -> Callable[[Exception, dict[str, Any]], Response | None]:
        return self.handle_precondition_exception

    def handle_precondition_exception(self, exc: Exception, context: dict[str, Any]) -> Response | None:
        response = precondition_exception_response(
            exc,
            context,
            type_uri=self.problem_type_uri,
            title=self.problem_title,
            trace_id="0123456789abcdef0123456789abcdef",
        )
        return response if response is not None else exception_handler(exc, context)

    def patch(self, request: Request) -> Response:
        expected = expected_version(request, field="version")
        if "unrelated_input" in request.data:
            raise ValidationError("Unrelated validation failure")
        if not expected.matches(2):
            raise EntityVersionConflict(expected=expected, actual=2)
        return Response({"version": 3}, headers=etag_header(3))


@pytest.mark.parametrize(
    ("headers", "data", "status", "pointer"),
    [
        ({}, {}, 428, None),
        ({"If-Match": "2"}, {}, 400, "#/If-Match"),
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
    if pointer is None:
        assert "errors" not in body
    else:
        assert body["errors"] == [{"detail": body["detail"], "pointer": pointer}]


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


@override_settings(TEMPLATES=[{"BACKEND": "django.template.backends.django.DjangoTemplates"}])
def test_html_error_response_preserves_the_selected_renderer_media_type() -> None:
    request = APIRequestFactory().patch("/example/", {}, format="json", headers={"Accept": "text/html"})
    response = UpdateView.as_view(renderer_classes=[StaticHTMLRenderer])(request)
    response.render()
    assert response.status_code == 428
    assert response["Content-Type"] == "text/html; charset=utf-8"
