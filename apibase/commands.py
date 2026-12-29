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


def lock_versioned(
    visible_rows: QuerySet[Row],
    pk: object,
    *,
    expected_version: int | ExpectedVersion,
    authorize: Callable[[Row], bool],
    get_version: Callable[[Row], int],
) -> Row:
    """Lock the target in the caller's transaction, then check scope, permission, and version.

    Use the queryset's explicit database alias or the model's write database.
    The caller must hold an open transaction on that database, keep it open until
    the writes finish, and roll it back when an exception propagates.

    An absent or hidden row raises the model's DoesNotExist. A false authorization
    raises PermissionDenied. Exceptions raised by `authorize` propagate, so a caller
    can report its own state errors before the version is compared.

    Under REPEATABLE READ, a plain SELECT earlier in the transaction fixes the
    snapshot used by the visibility query. Call this function before any other
    read there, or run the transaction under READ COMMITTED. If building the
    visibility queryset itself runs queries, pass an unfiltered queryset and
    check visibility inside `authorize` instead.
    """
    model = visible_rows.model
    database = visible_rows.select_for_update().db
    if not connections[database].in_atomic_block:
        raise TransactionManagementError("lock_versioned requires an open transaction on the write database.")
    row = model._base_manager.using(database).select_for_update().filter(pk=pk).order_by("pk").first()
    if row is None or not visible_rows.using(database).filter(pk=pk).exists():
        raise model.DoesNotExist  # type: ignore[attr-defined]
    if not authorize(row):
        raise PermissionDenied
    current = get_version(row)
    if not version_matches(expected_version, current):
        raise EntityVersionConflict(expected=expected_version, actual=current)
    return row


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

    The command starts its own transaction so earlier reads in a caller's
    transaction cannot establish the snapshot for the visibility query.
    Use `lock_versioned` when the caller must own the transaction.
    """
    database = visible_rows.select_for_update().db
    if not transaction.get_autocommit(using=database):
        raise TransactionManagementError("run_versioned must start its own transaction on the write database.")
    with transaction.atomic(using=database):
        row = lock_versioned(
            visible_rows,
            pk,
            expected_version=expected_version,
            authorize=authorize,
            get_version=get_version,
        )
        return perform(row, database)
