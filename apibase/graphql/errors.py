"""Format GraphQL errors with problem types and log unexpected exceptions."""

import logging
import re
from collections.abc import Callable, Mapping, Sequence

from graphql import GraphQLError
from graphql.language import FieldNode, ValueNode

from apibase.problems import ABOUT_BLANK, pointer

INTERNAL_ERROR_DETAIL = "サーバーでエラーが発生しました。"

_logger = logging.getLogger(__name__)
_VALUE_ERRORS = (ValueError, TypeError, ArithmeticError)
_VARIABLE_ERROR = re.compile(
    r"^Variable '\$(?P<name>[_A-Za-z][_0-9A-Za-z]*)' "
    r"(?:got invalid value|expected value of type|of required type|of non-null type)\b"
)
_ARGUMENT_ERROR = re.compile(
    r"^Argument '(?P<name>[_A-Za-z][_0-9A-Za-z]*)' "
    r"(?:of required type|of non-null type|has invalid value)\b"
)


def graphql_problem(
    message: str,
    *,
    type_uri: str,
    errors: Sequence[Mapping[str, str]] | None = None,
    extensions: Mapping[str, object] | None = None,
) -> GraphQLError:
    """Create a GraphQL error whose message and problem type are public."""
    problem_extensions = {**(extensions or {}), "type": type_uri}
    if errors is not None:
        problem_extensions["errors"] = [dict(error) for error in errors]
    return GraphQLError(message, extensions=problem_extensions)


def format_graphql_error(
    error: BaseException,
    *,
    validation_type_uri: str,
    map_error: Callable[[BaseException, BaseException], GraphQLError | None] | None = None,
    input_pointer: Callable[[GraphQLError, tuple[str, ...]], str | None] | None = None,
    trace_id: str | None = None,
    internal_error_detail: str = INTERNAL_ERROR_DETAIL,
    logger: logging.Logger | None = None,
    execution_started: bool = False,
) -> dict[str, object]:
    """Classify one GraphQL error while retaining its locations and path.

    A string in extensions.type marks a public error. The mapper can return
    a public error for an application exception after inspecting the received
    error and the original cause. An input pointer callback receives the error
    and the inferred path; return None to omit the pointer. Streaming adapters
    can set execution_started to mask unlocated failures after execution begins.
    The log record of an unexpected error carries the schema field name in
    graphql_field; the path is not logged because aliases are client input.
    """
    cause, cyclic = _original_error(error)
    public_error = None
    if not cyclic:
        if isinstance(error, GraphQLError) and isinstance((error.extensions or {}).get("type"), str):
            public_error = error
        elif map_error is not None:
            public_error = map_error(error, cause)
        if public_error is None and isinstance(error, GraphQLError):
            path = _input_path(error, cause, execution_started=execution_started)
            if path is not None:
                if input_pointer is not None:
                    location = input_pointer(error, path)
                else:
                    location = pointer(path) if path else None
                item = {"detail": error.message}
                if location is not None:
                    item["pointer"] = location
                public_error = graphql_problem(error.message, type_uri=validation_type_uri, errors=[item])
    if public_error is None:
        log_fields = {"graphql_field": _schema_field_name(error), "trace_id": trace_id}
        (logger or _logger).error(
            "Unexpected GraphQL error",
            exc_info=(type(cause), cause, cause.__traceback__),
            extra={key: value for key, value in log_fields.items() if value is not None},
        )
        public_error = graphql_problem(internal_error_detail, type_uri=ABOUT_BLANK)

    formatted: dict[str, object] = dict(error.formatted) if isinstance(error, GraphQLError) else {}
    extensions = dict(public_error.extensions or {})
    if trace_id is not None:
        extensions["trace_id"] = trace_id
    formatted.update(message=public_error.message, extensions=extensions)
    return formatted


def _schema_field_name(error: BaseException) -> str | None:
    nodes = (error.nodes or ()) if isinstance(error, GraphQLError) else ()
    return next((node.name.value for node in nodes if isinstance(node, FieldNode)), None)


def _original_error(error: BaseException) -> tuple[BaseException, bool]:
    seen: set[int] = set()
    cause = error
    while isinstance(cause, GraphQLError) and cause.original_error is not None:
        seen.add(id(cause))
        cause = cause.original_error
        if id(cause) in seen:
            return cause, True
    return cause, False


def _input_path(error: GraphQLError, cause: BaseException, *, execution_started: bool) -> tuple[str, ...] | None:
    if error.path is None:
        if execution_started and not error.locations:
            return None
        if not isinstance(cause, GraphQLError) and not (isinstance(cause, _VALUE_ERRORS) and error.locations):
            return None
        if match := _VARIABLE_ERROR.match(error.message):
            return ("variables", match["name"])
        return ()
    if (
        isinstance(cause, GraphQLError)
        and cause.path is None
        and cause.nodes
        and isinstance(cause.nodes[0], ValueNode)
    ):
        if match := _ARGUMENT_ERROR.match(cause.message):
            return (match["name"],)
    return None
