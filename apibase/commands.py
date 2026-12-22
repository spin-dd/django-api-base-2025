"""Transactional commands for versioned Django models."""

from collections.abc import Callable
from typing import TypeVar

from django.core.exceptions import PermissionDenied
from django.db import connections, transaction
from django.db.models import Model, QuerySet
from django.db.transaction import TransactionManagementError

from apibase.preconditions import EntityVersionConflict, ExpectedVersion, version_matches

Row = TypeVar("Row", bound=Model)
Result = TypeVar("Result")


def run_versioned(
    visible_rows: QuerySet[Row],
    pk: object,
    *,
    expected_version: int | ExpectedVersion,
    authorize: Callable[[Row], bool],
    get_version: Callable[[Row], int],
    perform: Callable[[Row, str], Result],
) -> Result:
    """Lock the target by primary key before checking scope, permission, and version.

    Use the queryset's explicit database alias or the model's write database
    for both the transaction and the visibility query. An absent or hidden row
    raises the model's DoesNotExist. A false authorization raises PermissionDenied.
    Exceptions from the callbacks propagate after rolling back this operation.
    The caller owns changes to the version and business state and must use the
    database alias passed to `perform` for the writes.

    An existing MySQL transaction must use Django's READ COMMITTED isolation
    level so the visibility query uses a fresh snapshot after the row lock.
    """
    model = visible_rows.model
    database = visible_rows.select_for_update().db
    connection = connections[database]
    if (
        connection.vendor == "mysql"
        and not connection.get_autocommit()
        and getattr(connection, "isolation_level", None) != "read committed"
    ):
        raise TransactionManagementError("run_versioned requires READ COMMITTED inside an existing MySQL transaction.")
    with transaction.atomic(using=database):
        row = model._base_manager.using(database).select_for_update().filter(pk=pk).order_by("pk").first()
        if row is None or not visible_rows.using(database).filter(pk=pk).exists():
            raise model.DoesNotExist  # type: ignore[attr-defined]
        if not authorize(row):
            raise PermissionDenied
        current = get_version(row)
        if not version_matches(expected_version, current):
            raise EntityVersionConflict(expected=expected_version, actual=current)
        return perform(row, database)
