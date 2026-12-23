import logging
from typing import NoReturn

import pytest
from graphql import (
    GraphQLError,
    GraphQLField,
    GraphQLObjectType,
    GraphQLResolveInfo,
    GraphQLScalarType,
    GraphQLSchema,
    GraphQLString,
    build_schema,
    graphql_sync,
)
from graphql.language import ValueNode

from apibase.graphql.errors import format_graphql_error, graphql_problem

VALIDATION_URI = "https://example.test/problems/validation-error"
CONFLICT_URI = "https://example.test/problems/conflict"
TRACE_ID = "0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize(
    ("document", "variables"),
    [
        ("query ($value: Broken!) { result(value: $value) }", {"value": "input"}),
        ('{ result(value: "input") }', None),
    ],
)
def test_masks_internal_scalar_errors_and_logs_the_original_exception(
    document: str,
    variables: dict[str, object] | None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    internal = RuntimeError("Unexpected scalar failure")

    def parse_value(value: object) -> NoReturn:
        raise internal

    def parse_literal(node: ValueNode, variables: dict[str, object] | None = None) -> NoReturn:
        raise internal

    scalar = GraphQLScalarType("Broken", parse_value=parse_value, parse_literal=parse_literal)
    schema = GraphQLSchema(
        query=GraphQLObjectType("Query", {"result": GraphQLField(GraphQLString, {"value": scalar})})
    )
    result = graphql_sync(schema, document, variable_values=variables)
    assert result.errors and len(result.errors) == 1
    error = result.errors[0]

    assert format_graphql_error(error, validation_type_uri=VALIDATION_URI, trace_id=TRACE_ID) == {
        "message": "サーバーでエラーが発生しました。",
        "locations": error.formatted["locations"],
        "extensions": {"type": "about:blank", "trace_id": TRACE_ID},
    }
    record = next(record for record in caplog.records if record.levelno == logging.ERROR)
    assert record.exc_info == (RuntimeError, internal, internal.__traceback__)
    assert internal.__traceback__ is not None
    assert vars(record)["trace_id"] == TRACE_ID


@pytest.mark.parametrize(
    ("document", "variables", "expected_pointer", "expected_path"),
    [
        ("query ($value: Int!) { result(number: $value) }", {"value": "text"}, "#/variables/value", None),
        ("query ($value: Int = 1) { result(number: $value) }", {"value": None}, "#/number", ["result"]),
        ("{", None, None, None),
    ],
)
def test_preserves_graphql_input_errors(
    document: str, variables: dict[str, object] | None, expected_pointer: str | None, expected_path: list[str] | None
) -> None:
    result = graphql_sync(
        build_schema("type Query { result(number: Int!): Int }"), document, variable_values=variables
    )
    assert result.errors and len(result.errors) == 1
    error = result.errors[0]

    formatted = format_graphql_error(error, validation_type_uri=VALIDATION_URI)

    item = {"detail": error.message}
    if expected_pointer is not None:
        item["pointer"] = expected_pointer
    assert formatted["extensions"] == {"type": VALIDATION_URI, "errors": [item]}
    assert formatted["message"] == error.message
    assert formatted["locations"] == error.formatted["locations"]
    assert formatted.get("path") == expected_path

    formatted = format_graphql_error(
        error, validation_type_uri=VALIDATION_URI, input_pointer=lambda _error, _path: "#"
    )
    assert formatted["extensions"] == {"type": VALIDATION_URI, "errors": [{"detail": error.message, "pointer": "#"}]}


def test_preserves_known_graphql_errors_and_extensions() -> None:
    def resolve(root: object, info: GraphQLResolveInfo) -> NoReturn:
        raise graphql_problem(
            "Refresh the record.",
            type_uri=CONFLICT_URI,
            extensions={"code": "CONFLICT"},
        )

    schema = GraphQLSchema(query=GraphQLObjectType("Query", {"result": GraphQLField(GraphQLString, resolve=resolve)}))
    result = graphql_sync(schema, "{ result }")
    assert result.errors and len(result.errors) == 1

    assert format_graphql_error(result.errors[0], validation_type_uri=VALIDATION_URI) == {
        "message": "Refresh the record.",
        "locations": [{"line": 1, "column": 3}],
        "path": ["result"],
        "extensions": {"type": CONFLICT_URI, "code": "CONFLICT"},
    }


def test_applies_consumer_mapping_to_the_original_exception() -> None:
    def resolve(root: object, info: GraphQLResolveInfo) -> NoReturn:
        raise LookupError("Record changed")

    def map_error(error: BaseException, cause: BaseException) -> GraphQLError | None:
        if isinstance(cause, LookupError):
            return graphql_problem(
                "Refresh the record.",
                type_uri=CONFLICT_URI,
                errors=[{"detail": "Refresh the version.", "pointer": "#/version"}],
            )
        return None

    schema = GraphQLSchema(query=GraphQLObjectType("Query", {"result": GraphQLField(GraphQLString, resolve=resolve)}))
    result = graphql_sync(schema, "{ result }")
    assert result.errors and len(result.errors) == 1

    assert format_graphql_error(result.errors[0], validation_type_uri=VALIDATION_URI, map_error=map_error) == {
        "message": "Refresh the record.",
        "locations": [{"line": 1, "column": 3}],
        "path": ["result"],
        "extensions": {
            "type": CONFLICT_URI,
            "errors": [{"detail": "Refresh the version.", "pointer": "#/version"}],
        },
    }


def test_logs_the_schema_field_name_instead_of_the_client_alias(caplog: pytest.LogCaptureFixture) -> None:
    def resolve(root: object, info: GraphQLResolveInfo) -> NoReturn:
        raise RuntimeError("Unexpected resolver failure")

    schema = GraphQLSchema(query=GraphQLObjectType("Query", {"result": GraphQLField(GraphQLString, resolve=resolve)}))
    result = graphql_sync(schema, "{ client_alias: result }")
    assert result.errors and len(result.errors) == 1

    formatted = format_graphql_error(result.errors[0], validation_type_uri=VALIDATION_URI)

    assert formatted["path"] == ["client_alias"]
    record = next(record for record in caplog.records if record.levelno == logging.ERROR)
    assert vars(record)["graphql_field"] == "result"


def test_masks_cyclic_error_chain_even_with_a_problem_type(caplog: pytest.LogCaptureFixture) -> None:
    error = graphql_problem("Unexpected GraphQL error", type_uri=CONFLICT_URI)
    error.original_error = error

    assert format_graphql_error(error, validation_type_uri=VALIDATION_URI) == {
        "message": "サーバーでエラーが発生しました。",
        "extensions": {"type": "about:blank"},
    }
    assert any(record.exc_info and record.exc_info[1] is error for record in caplog.records)


def test_masks_unlocated_errors_after_execution_begins(caplog: pytest.LogCaptureFixture) -> None:
    error = GraphQLError("Unexpected subscription failure")

    assert format_graphql_error(error, validation_type_uri=VALIDATION_URI, execution_started=True) == {
        "message": "サーバーでエラーが発生しました。",
        "extensions": {"type": "about:blank"},
    }
    assert any(record.exc_info and record.exc_info[1] is error for record in caplog.records)
