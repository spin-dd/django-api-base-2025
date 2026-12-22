"""DRF adapters for version-based If-Match preconditions."""

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from django.http import JsonResponse
from django.utils.translation import gettext, gettext_lazy

from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.renderers import BrowsableAPIRenderer, JSONRenderer, TemplateHTMLRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import exception_handler
from rest_framework_csv.renderers import CSVRenderer

from apibase.preconditions import EntityVersionConflict, ExpectedVersion, parse_if_match
from apibase.problems import PROBLEM_MEDIA_TYPE, problem_details


class PreconditionRequired(APIException):
    """The request is missing the required If-Match header."""

    status_code = status.HTTP_428_PRECONDITION_REQUIRED
    default_detail = gettext_lazy("An If-Match header is required.")
    default_code = "precondition_required"


class InvalidIfMatch(ValidationError):
    """The update precondition was supplied in an invalid form."""

    def __init__(self, detail: str, *, field: str | None = None) -> None:
        self.field = field
        self.message = detail
        super().__init__(detail if field is None else {field: detail})


class PreconditionFailed(APIException):
    """The requested version is stale or does not match."""

    status_code = status.HTTP_412_PRECONDITION_FAILED
    default_detail = gettext_lazy("The resource has changed. Reload it and try again.")
    default_code = "entity_version_conflict"


def expected_version(request: Request, *, field: str | None = None) -> ExpectedVersion:
    """Read a required If-Match and optionally reject a named body field."""
    header = request.headers.get("If-Match")
    if header is None:
        raise PreconditionRequired()
    try:
        expected = parse_if_match(header)
    except ValueError as exc:
        raise InvalidIfMatch(gettext("If-Match has an invalid format.")) from exc
    if field is not None:
        data = request.data
        if isinstance(data, Mapping) and field in data:
            raise InvalidIfMatch(gettext("Specify the version in the If-Match header."), field=field)
    return expected


def etag(version: int) -> str:
    """Format a version as a strong entity tag."""
    return f'"{version}"'


def etag_header(version: int) -> dict[str, str]:
    """Build the headers for a response containing one versioned resource."""
    return {"ETag": etag(version)}


def precondition_exception_response(
    exc: Exception,
    context: dict[str, Any],
    *,
    type_uri: str,
    title: str | None = None,
    detail: str | None = None,
    trace_id: str | None = None,
) -> Response | JsonResponse | None:
    """Render version precondition exceptions and defer others to the caller."""
    if isinstance(exc, EntityVersionConflict):
        exc = PreconditionFailed()
    if not isinstance(exc, (PreconditionRequired, InvalidIfMatch, PreconditionFailed)):
        return None
    response = exception_handler(exc, context)
    assert response is not None
    if isinstance(exc, InvalidIfMatch):
        default_detail = exc.message
        error = {"detail": default_detail}
        if exc.field is not None:
            field = quote(exc.field.replace("~", "~0").replace("/", "~1"), safe="")
            error["pointer"] = f"#/{field}"
        errors = [error]
    else:
        default_detail = str(exc.detail)
        errors = None
    body = problem_details(
        status=response.status_code,
        detail=default_detail if detail is None else detail,
        type_uri=type_uri,
        title=title,
        errors=errors,
        trace_id=trace_id,
    )
    renderer = getattr(context.get("request"), "accepted_renderer", None)
    if renderer is not None and not isinstance(
        renderer, (JSONRenderer, BrowsableAPIRenderer, TemplateHTMLRenderer, CSVRenderer)
    ):
        headers = {name: value for name, value in response.headers.items() if name.lower() != "content-type"}
        return JsonResponse(body, status=response.status_code, headers=headers, content_type=PROBLEM_MEDIA_TYPE)
    response.data = body
    if renderer is None or isinstance(renderer, JSONRenderer):
        response.content_type = PROBLEM_MEDIA_TYPE
    return response
