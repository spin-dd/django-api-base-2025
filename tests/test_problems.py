from apibase.problems import first_message, problem_details, validation_errors


def test_problem_details_serializes_consumer_fields() -> None:
    assert problem_details(
        status=412,
        type_uri="https://example.test/problems/version-conflict",
        title="Version conflict",
        detail="The record has changed.",
        errors=[{"detail": "Refresh the version.", "pointer": "#/version"}],
        trace_id="0123456789abcdef0123456789abcdef",
        extensions={"instance": "/records/1", "status": 200},
    ) == {
        "type": "https://example.test/problems/version-conflict",
        "title": "Version conflict",
        "status": 412,
        "detail": "The record has changed.",
        "errors": [{"detail": "Refresh the version.", "pointer": "#/version"}],
        "trace_id": "0123456789abcdef0123456789abcdef",
        "instance": "/records/1",
    }


def test_problem_details_defaults_to_the_http_status() -> None:
    assert problem_details(status=500, detail="An error occurred.") == {
        "type": "about:blank",
        "title": "Internal Server Error",
        "status": 500,
        "detail": "An error occurred.",
    }


def test_validation_errors_preserve_nested_positions_and_general_messages() -> None:
    errors = validation_errors(
        {"rows": [{"note/~ #": ["Required.", "Expected text."]}], "non_field_errors": ["Invalid row."]}
    )

    assert errors == [
        {"detail": "Required.", "pointer": "#/rows/0/note~1~0%20%23"},
        {"detail": "Expected text.", "pointer": "#/rows/0/note~1~0%20%23"},
        {"detail": "Invalid row."},
    ]
    assert first_message(errors, "Invalid input.") == "Invalid row."
