"""RFC 9457 problem response bodies and RFC 6901 input pointers."""

from collections.abc import Collection, Mapping, Sequence
from http import HTTPStatus
from urllib.parse import quote

ABOUT_BLANK = "about:blank"
PROBLEM_MEDIA_TYPE = "application/problem+json"

_MEMBERS = frozenset({"type", "title", "status", "detail", "errors", "trace_id"})
_FRAGMENT_SAFE = "!$&'()*+,;=:@?"


def problem_details(
    *,
    status: int,
    detail: str,
    type_uri: str = ABOUT_BLANK,
    title: str | None = None,
    errors: Sequence[Mapping[str, str]] | None = None,
    trace_id: str | None = None,
    extensions: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Build a problem body with the caller's type URI and optional extension members."""
    if title is None:
        try:
            title = HTTPStatus(status).phrase
        except ValueError:
            title = "Error"
    body: dict[str, object] = {
        "type": type_uri,
        "title": title,
        "status": status,
        "detail": detail,
    }
    if errors is not None:
        body["errors"] = [dict(error) for error in errors]
    if trace_id is not None:
        body["trace_id"] = trace_id
    if extensions is not None:
        body.update((key, value) for key, value in extensions.items() if key not in _MEMBERS)
    return body


def pointer(path: Sequence[str | int]) -> str:
    """Encode a JSON Pointer as a URI fragment."""
    tokens = (quote(str(token).replace("~", "~0").replace("/", "~1"), safe=_FRAGMENT_SAFE) for token in path)
    return "#" + "".join(f"/{token}" for token in tokens)


def validation_errors(
    detail: object,
    path: tuple[str | int, ...] = (),
    *,
    non_field_keys: Collection[str] = ("non_field_errors", "detail"),
) -> list[dict[str, str]]:
    """Flatten input errors, omitting the pointer for messages without a field."""
    if isinstance(detail, Mapping):
        return [
            error
            for key, value in detail.items()
            for error in validation_errors(
                value,
                path if str(key) in non_field_keys else (*path, str(key)),
                non_field_keys=non_field_keys,
            )
        ]
    if isinstance(detail, (list, tuple)):
        return [
            error
            for index, value in enumerate(detail)
            for error in validation_errors(
                value,
                (*path, index) if isinstance(value, (Mapping, list, tuple)) else path,
                non_field_keys=non_field_keys,
            )
        ]
    if path:
        return [{"detail": str(detail), "pointer": pointer(path)}]
    return [{"detail": str(detail)}]


def first_message(errors: Sequence[Mapping[str, str]], default: str) -> str:
    """Prefer the first general error, then the first field error."""
    fallback = errors[0]["detail"] if errors else default
    return next((error["detail"] for error in errors if "pointer" not in error), fallback)
