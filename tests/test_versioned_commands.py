from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep

from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.db.transaction import TransactionManagementError
from django.test import override_settings

import pytest

from apibase.commands import lock_versioned, run_versioned
from apibase.preconditions import EntityVersionConflict, parse_if_match
from tests.models import VersionedItem


class DefaultWriteRouter:
    def db_for_write(self, model: type[VersionedItem], **hints: object) -> str:
        return "default"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("visible", "authorized", "expected", "error", "checks"),
    [
        (False, True, "1", VersionedItem.DoesNotExist, []),
        (True, False, "1", PermissionDenied, ["permission"]),
        (True, True, "1", EntityVersionConflict, ["permission", "version"]),
        (True, True, "2", None, ["permission", "version", "write"]),
    ],
)
def test_checks_access_before_version_and_write(
    visible: bool,
    authorized: bool,
    expected: str,
    error: type[Exception] | None,
    checks: list[str],
) -> None:
    item = VersionedItem.objects.create(name="original", version=2)
    visible_rows = VersionedItem.objects.all() if visible else VersionedItem.objects.none()
    calls: list[str] = []

    def authorize(row: VersionedItem) -> bool:
        calls.append("permission")
        assert row.pk == item.pk
        return authorized

    def get_version(row: VersionedItem) -> int:
        calls.append("version")
        return row.version

    def perform(row: VersionedItem, using: str) -> str:
        calls.append("write")
        row.name = "updated"
        row.save(using=using, update_fields=["name"])
        return row.name

    def update() -> str:
        return run_versioned(
            visible_rows,
            item.pk,
            expected_version=parse_if_match(f'W/"2", "{expected}"'),
            authorize=authorize,
            get_version=get_version,
            perform=perform,
        )

    if error is None:
        assert update() == "updated"
    else:
        with pytest.raises(error) as failure:
            update()
        if isinstance(failure.value, EntityVersionConflict):
            assert failure.value.expected == parse_if_match('"1"')
            assert failure.value.actual == 2
    assert calls == checks
    item.refresh_from_db()
    assert item.name == ("updated" if error is None else "original")


@pytest.mark.django_db(transaction=True)
def test_missing_and_hidden_have_the_same_exception() -> None:
    item = VersionedItem.objects.create(name="hidden")

    def unreachable(row: VersionedItem) -> int:
        pytest.fail(f"Read version of row {row.pk} without access")

    def perform(row: VersionedItem, using: str) -> None:
        pytest.fail(f"Updated row {row.pk} without access")

    errors = []
    for pk in (item.pk, item.pk + 1):
        with pytest.raises(VersionedItem.DoesNotExist) as failure:
            run_versioned(
                VersionedItem.objects.none(),
                pk,
                expected_version=parse_if_match("*"),
                authorize=lambda row: True,
                get_version=unreachable,
                perform=perform,
            )
        errors.append(failure.value.args)
    assert errors[0] == errors[1]


@pytest.mark.django_db(transaction=True, databases=["default", "nested"])
@override_settings(DATABASE_ROUTERS=[DefaultWriteRouter()])
def test_callback_failure_rolls_back_on_the_selected_database() -> None:
    item = VersionedItem.objects.using("nested").create(name="original")
    VersionedItem.objects.create(pk=item.pk, name="other database")

    def perform(row: VersionedItem, using: str) -> None:
        row.name = "partial write"
        row.version += 1
        row.save(using=using, update_fields=["name", "version"])
        raise ValueError("failed after writing")

    with pytest.raises(ValueError, match="failed after writing"):
        run_versioned(
            VersionedItem.objects.using("nested"),
            item.pk,
            expected_version=1,
            authorize=lambda row: True,
            get_version=lambda row: row.version,
            perform=perform,
        )
    item.refresh_from_db()
    assert (item.name, item.version) == ("original", 1)
    assert VersionedItem.objects.get(pk=item.pk).name == "other database"


def _mysql_thread_id() -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT PS_CURRENT_THREAD_ID()")
        return int(cursor.fetchone()[0])


def _wait_for_row_lock(blocking_id: int, requesting_id: int, finished: Callable[[], bool]) -> bool:
    with connection.cursor() as cursor:
        deadline = monotonic() + 5
        while monotonic() < deadline and not finished():
            cursor.execute(
                "SELECT 1 FROM performance_schema.data_lock_waits "
                "WHERE BLOCKING_THREAD_ID = %s AND REQUESTING_THREAD_ID = %s",
                (blocking_id, requesting_id),
            )
            if cursor.fetchone() is not None:
                return True
            sleep(0.01)
    return False


def _run_with_stale_version(pk: int) -> None:
    def perform(row: VersionedItem, using: str) -> None:
        pytest.fail(f"Updated row {row.pk} with a stale version")

    run_versioned(
        VersionedItem.objects.all(),
        pk,
        expected_version=1,
        authorize=lambda row: True,
        get_version=lambda row: row.version,
        perform=perform,
    )


def _lock_with_stale_version(pk: int) -> None:
    with transaction.atomic():
        lock_versioned(
            VersionedItem.objects.all(),
            pk,
            expected_version=1,
            authorize=lambda row: True,
            get_version=lambda row: row.version,
        )


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "mysql", reason="Requires MySQL row locks and Performance Schema")
@pytest.mark.parametrize("second_write", [_run_with_stale_version, _lock_with_stale_version])
def test_second_writer_waits_for_lock_and_compares_the_committed_version(
    second_write: Callable[[int], None],
) -> None:
    item = VersionedItem.objects.create(name="original")
    started: Queue[int] = Queue()

    def second_writer() -> None:
        try:
            started.put(_mysql_thread_id())
            second_write(item.pk)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            item.name = "first write"
            item.version = 2
            item.save(update_fields=["name", "version"])
            future = pool.submit(second_writer)
            assert _wait_for_row_lock(_mysql_thread_id(), started.get(timeout=5), future.done)
        with pytest.raises(EntityVersionConflict) as failure:
            future.result(timeout=5)
    assert failure.value.actual == 2
    item.refresh_from_db()
    assert (item.name, item.version) == ("first write", 2)


@pytest.mark.django_db(transaction=True)
def test_command_owns_an_outermost_transaction() -> None:
    item = VersionedItem.objects.create(name="original")
    with transaction.atomic(), pytest.raises(TransactionManagementError, match="must start its own transaction"):
        run_versioned(
            VersionedItem.objects.all(),
            item.pk,
            expected_version=1,
            authorize=lambda row: True,
            get_version=lambda row: row.version,
            perform=lambda row, using: row,
        )


class EditLocked(Exception):
    pass


@pytest.mark.django_db
def test_lock_returns_the_row_inside_the_callers_transaction() -> None:
    item = VersionedItem.objects.create(name="original", version=2)
    row = lock_versioned(
        VersionedItem.objects.all(),
        item.pk,
        expected_version=parse_if_match('"2"'),
        authorize=lambda row: True,
        get_version=lambda row: row.version,
    )
    assert row == item


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("visible", "authorization", "error"),
    [
        (False, True, VersionedItem.DoesNotExist),
        (True, False, PermissionDenied),
        (True, EditLocked(), EditLocked),
        (True, True, EntityVersionConflict),
    ],
)
def test_lock_checks_scope_and_authorization_before_version(
    visible: bool, authorization: bool | Exception, error: type[Exception]
) -> None:
    item = VersionedItem.objects.create(name="original", version=2)

    def authorize(row: VersionedItem) -> bool:
        if isinstance(authorization, Exception):
            raise authorization
        return authorization

    with pytest.raises(error) as failure:
        lock_versioned(
            VersionedItem.objects.all() if visible else VersionedItem.objects.none(),
            item.pk,
            expected_version=1,
            authorize=authorize,
            get_version=lambda row: row.version,
        )
    if isinstance(failure.value, EntityVersionConflict):
        assert (failure.value.expected, failure.value.actual) == (1, 2)


@pytest.mark.django_db(transaction=True, databases=["default", "nested"])
def test_lock_requires_a_transaction_on_the_selected_database() -> None:
    item = VersionedItem.objects.using("nested").create(name="original")
    with transaction.atomic(using="default"), pytest.raises(TransactionManagementError, match="open transaction"):
        lock_versioned(
            VersionedItem.objects.using("nested"),
            item.pk,
            expected_version=1,
            authorize=lambda row: True,
            get_version=lambda row: row.version,
        )
    with transaction.atomic(using="nested"):
        row = lock_versioned(
            VersionedItem.objects.using("nested"),
            item.pk,
            expected_version=1,
            authorize=lambda row: True,
            get_version=lambda row: row.version,
        )
    assert row == item
    assert row._state.db == "nested"
