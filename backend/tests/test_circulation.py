"""Обслуживание: бизнес-сценарии, коды ошибок, аудит, права и конкурентность."""

from __future__ import annotations

import threading
from decimal import Decimal

import psycopg
import pytest

from tests.conftest import TEST_MIGRATION_URL, normalize_dsn
from tests.helpers import seed_catalog, seed_reader, seed_staff


@pytest.fixture
def world(owner_db, password_hash):
    ids = seed_catalog(owner_db)
    ids["employee_id"] = seed_staff(owner_db, password_hash, login="emp@test.local")["employee_id"]
    first = seed_reader(owner_db, password_hash, login="r1@test.local")
    second = seed_reader(owner_db, password_hash, login="r2@test.local")
    ids.update(r1=first["reader_id"], r2=second["reader_id"], rcat=first["reader_category_id"])
    return ids


def one(db, sql, *args):
    return db.execute(sql, args).fetchone()[0]


def issue(db, w, reader="r1", copy_id=None):
    return one(
        db, "SELECT issue_loan(%s, %s, %s)", copy_id or w["copy_id"], w[reader], w["employee_id"]
    )


def add_copy(db, w, suffix):
    return one(
        db,
        "INSERT INTO book_copies (book_id, inventory_number, barcode) VALUES (%s, %s, %s) RETURNING copy_id",
        w["book_id"],
        f"INV-{suffix}",
        f"BC-{suffix}",
    )


def copy_status(db, w):
    return one(db, "SELECT status FROM book_copies WHERE copy_id = %s", w["copy_id"])


def make_overdue(db, loan_id, days=3):
    db.execute(
        "UPDATE loans SET issued_at = now() - make_interval(days => %s), "
        "due_at = now() - make_interval(days => %s) WHERE loan_id = %s",
        (days + 10, days, loan_id),
    )


def fails(code, func, *args):
    with pytest.raises(psycopg.Error) as info:
        func(*args)
    assert info.value.sqlstate == code


def test_issue_return_overdue_and_pay(owner_db, world):
    loan = issue(owner_db, world)
    assert copy_status(owner_db, world) == "loaned"
    fails("LB001", issue, owner_db, world, "r2")
    make_overdue(owner_db, loan)
    total = one(owner_db, "SELECT return_loan(%s, %s, 'good')", loan, world["employee_id"])
    assert total == Decimal("15.00")
    assert copy_status(owner_db, world) == "available"
    fails("LB008", one, owner_db, "SELECT return_loan(%s, %s, 'good')", loan, world["employee_id"])
    fine = one(owner_db, "SELECT fine_id FROM fines WHERE loan_id = %s", loan)
    owner_db.execute("SELECT pay_fine(%s, %s)", (fine, world["employee_id"]))
    fails("LB012", one, owner_db, "SELECT waive_fine(%s, %s)", fine, world["employee_id"])


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        ("UPDATE readers SET status = 'blocked'", "LB002"),
        ("UPDATE reader_categories SET max_active_loans = 1", "LB003"),
        (
            "UPDATE loans SET issued_at = now() - interval '9 days', due_at = now() - interval '1 day'",
            "LB004",
        ),
        (
            "INSERT INTO fines (reader_id, fine_type, amount, reason) "
            "SELECT reader_id, 'other', 1000, 'долг' FROM readers",
            "LB005",
        ),
    ],
)
def test_issue_refusals(owner_db, world, setup, code):
    issue(owner_db, world)
    other = add_copy(owner_db, world, "2")
    owner_db.execute(setup)
    fails(code, issue, owner_db, world, "r1", other)
    assert one(owner_db, "SELECT status FROM book_copies WHERE copy_id = %s", other) == "available"
    assert one(owner_db, "SELECT count(*) FROM loans") == 1


def test_reservation_queue(owner_db, world):
    loan = issue(owner_db, world)
    res = one(owner_db, "SELECT reserve_book(%s, %s)", world["r2"], world["book_id"])
    fails("LB006", one, owner_db, "SELECT reserve_book(%s, %s)", world["r2"], world["book_id"])
    fails("LB010", one, owner_db, "SELECT renew_loan(%s)", loan)
    owner_db.execute("SELECT return_loan(%s, %s, 'worn')", (loan, world["employee_id"]))
    assert copy_status(owner_db, world) == "reserved"
    fails("LB007", issue, owner_db, world, "r1")
    new_loan = issue(owner_db, world, "r2")
    row = owner_db.execute(
        "SELECT status, fulfilled_loan_id FROM reservations WHERE reservation_id = %s", (res,)
    ).fetchone()
    assert row == ("fulfilled", new_loan)
    fails("LB009", one, owner_db, "SELECT cancel_reservation(%s)", res)


def test_expired_reservation_releases_copy(owner_db, world):
    res = one(owner_db, "SELECT reserve_book(%s, %s)", world["r1"], world["book_id"])
    owner_db.execute(
        "UPDATE reservations SET created_at = now() - interval '9 days', "
        "ready_at = now() - interval '8 days', expires_at = now() - interval '5 days' "
        "WHERE reservation_id = %s",
        (res,),
    )
    assert one(owner_db, "SELECT expire_reservations()") == 1
    assert copy_status(owner_db, world) == "available"


def test_damaged_and_lost(owner_db, world):
    loan = issue(owner_db, world)
    args = (loan, world["employee_id"])
    total = one(owner_db, "SELECT return_loan(%s, %s, 'damaged', NULL, 200)", *args)
    assert total == Decimal("200.00")
    assert copy_status(owner_db, world) == "written_off"
    other = add_copy(owner_db, world, "2")
    owner_db.execute("UPDATE book_copies SET replacement_price = 500 WHERE copy_id = %s", (other,))
    owner_db.execute("UPDATE reader_categories SET max_unpaid_fine = 1000")
    lost = issue(owner_db, world, "r1", other)
    assert one(owner_db, "SELECT mark_loan_lost(%s)", lost) == Decimal("500.00")
    assert one(owner_db, "SELECT status FROM book_copies WHERE copy_id = %s", other) == "lost"


def test_audit_and_privileges(owner_db, world):
    owner_db.execute("UPDATE readers SET phone = '+7 900 000-00-00' WHERE reader_id = %s", (world["r1"],))
    owner_db.execute("DELETE FROM user_accounts WHERE reader_id = %s", (world["r2"],))
    owner_db.execute("DELETE FROM readers WHERE reader_id = %s", (world["r2"],))
    operations = owner_db.execute(
        "SELECT operation, old_data IS NULL, new_data IS NULL FROM audit_log "
        "WHERE entity_name = 'readers' ORDER BY audit_id"
    ).fetchall()
    assert ("INSERT", True, False) in operations
    assert ("UPDATE", False, False) in operations
    assert ("DELETE", False, True) in operations
    assert not one(owner_db, "SELECT has_table_privilege('library_app', 'audit_log', 'SELECT')")
    assert not one(owner_db, "SELECT has_table_privilege('library_app', 'loans', 'INSERT')")
    assert not one(
        owner_db, "SELECT has_function_privilege('library_app', 'lib_release_copy(bigint)', 'EXECUTE')"
    )


@pytest.mark.parametrize(("same_copy", "code"), [(True, "LB001"), (False, "LB003")])
def test_concurrent_issue(owner_db, world, same_copy, code):
    """Вторая транзакция ждёт блокировку и получает бизнес-ошибку, а не двойную выдачу."""
    second_copy = world["copy_id"] if same_copy else add_copy(owner_db, world, "2")
    second_reader = world["r2"] if same_copy else world["r1"]
    owner_db.execute("UPDATE reader_categories SET max_active_loans = 1")
    dsn = normalize_dsn(TEST_MIGRATION_URL)
    errors: list[str] = []

    with psycopg.connect(dsn) as first, psycopg.connect(dsn) as second:

        def competitor() -> None:
            try:
                second.execute(
                    "SELECT issue_loan(%s, %s, %s)", (second_copy, second_reader, world["employee_id"])
                )
                second.commit()
            except psycopg.Error as exc:
                errors.append(exc.sqlstate)
                second.rollback()

        issue(first, world)
        thread = threading.Thread(target=competitor)
        thread.start()
        thread.join(timeout=1)
        assert thread.is_alive(), "вторая транзакция должна ждать блокировку"
        first.commit()
        thread.join(timeout=10)

    assert errors == [code]
    assert one(owner_db, "SELECT count(*) FROM loans WHERE status = 'active'") == 1


async def test_api_issue_return_and_roles(client, owner_db, world, librarian_headers):
    body = {"barcode": "BC-TEST-0001", "reader_id": world["r1"]}
    assert (await client.post("/api/v1/loans", json=body)).status_code == 401
    created = await client.post("/api/v1/loans", json=body, headers=librarian_headers)
    assert created.status_code == 201, created.text
    repeated = await client.post("/api/v1/loans", json=body, headers=librarian_headers)
    assert repeated.status_code == 409
    assert repeated.json()["error"]["code"] == "copy_not_available"
    loan_id = created.json()["loan_id"]
    returned = await client.post(f"/api/v1/loans/{loan_id}/return", json={}, headers=librarian_headers)
    assert returned.status_code == 200, returned.text
    assert returned.json()["status"] == "returned"
    listed = await client.get("/api/v1/loans?status=returned", headers=librarian_headers)
    assert listed.json()["total"] == 1
    app_user_id = one(
        owner_db, "SELECT app_user_id FROM audit_log WHERE entity_name = 'loans' ORDER BY audit_id LIMIT 1"
    )
    assert app_user_id is not None
