"""Читательский кабинет: изоляция данных, бронирование и отмена."""

from __future__ import annotations

from tests.conftest import DEFAULT_PASSWORD
from tests.helpers import login_headers, seed_catalog, seed_reader, seed_staff

PREFIX = "/api/v1/cabinet"


def one(db, sql, *args):
    return db.execute(sql, args).fetchone()[0]


async def _world(owner_db, password_hash):
    ids = seed_catalog(owner_db)
    staff = seed_staff(owner_db, password_hash, login="emp@test.local")
    r1 = seed_reader(owner_db, password_hash, login="reader1@test.local")
    r2 = seed_reader(owner_db, password_hash, login="reader2@test.local")
    ids.update(employee_id=staff["employee_id"], r1=r1["reader_id"], r2=r2["reader_id"])
    return ids


async def test_cabinet_requires_reader_role(client, owner_db, password_hash, librarian_headers):
    assert (await client.get(f"{PREFIX}/profile")).status_code == 401
    assert (await client.get(f"{PREFIX}/profile", headers=librarian_headers)).status_code == 403
    assert (await client.get(f"{PREFIX}/loans", headers=librarian_headers)).status_code == 403
    assert (await client.get(f"{PREFIX}/fines", headers=librarian_headers)).status_code == 403
    assert (
        await client.post(f"{PREFIX}/reservations", headers=librarian_headers, json={"book_id": 1})
    ).status_code == 403


async def test_cabinet_profile_and_data_isolation(client, owner_db, password_hash):
    world = await _world(owner_db, password_hash)
    headers1 = await login_headers(client, "reader1@test.local", DEFAULT_PASSWORD)
    headers2 = await login_headers(client, "reader2@test.local", DEFAULT_PASSWORD)

    loan_id = one(
        owner_db,
        "SELECT issue_loan(%s, %s, %s)",
        world["copy_id"],
        world["r1"],
        world["employee_id"],
    )
    owner_db.execute(
        "UPDATE loans SET issued_at = now() - interval '13 days', "
        "due_at = now() - interval '3 days' WHERE loan_id = %s",
        (loan_id,),
    )

    profile = await client.get(f"{PREFIX}/profile", headers=headers1)
    assert profile.status_code == 200, profile.text
    body = profile.json()
    assert body["reader_id"] == world["r1"]
    assert body["category_name"] == "Студент"
    assert body["active_loans"] == 1
    assert body["overdue_loans"] == 1
    assert float(body["unpaid_fines_total"]) == 0.0

    loans1 = await client.get(f"{PREFIX}/loans", headers=headers1)
    assert loans1.status_code == 200
    assert loans1.json()["total"] == 1
    assert loans1.json()["items"][0]["loan_id"] == loan_id
    assert loans1.json()["items"][0]["reader_id"] == world["r1"]
    overdue = await client.get(f"{PREFIX}/loans", headers=headers1, params={"overdue": True})
    assert overdue.json()["total"] == 1

    loans2 = await client.get(f"{PREFIX}/loans", headers=headers2)
    assert loans2.status_code == 200
    assert loans2.json()["total"] == 0

    # Просроченный возврат через сотрудника создаёт штраф читателю r1.
    one(owner_db, "SELECT return_loan(%s, %s, 'good')", loan_id, world["employee_id"])
    fines1 = await client.get(f"{PREFIX}/fines", headers=headers1)
    assert fines1.status_code == 200
    assert fines1.json()["total"] == 1
    assert fines1.json()["items"][0]["reader_id"] == world["r1"]
    assert float(fines1.json()["items"][0]["amount"]) == 15.0
    fines2 = await client.get(f"{PREFIX}/fines", headers=headers2)
    assert fines2.json()["total"] == 0
    profile_after = await client.get(f"{PREFIX}/profile", headers=headers1)
    assert float(profile_after.json()["unpaid_fines_total"]) == 15.0


async def test_cabinet_reservation_create_cancel_and_ownership(client, owner_db, password_hash):
    world = await _world(owner_db, password_hash)
    headers1 = await login_headers(client, "reader1@test.local", DEFAULT_PASSWORD)
    headers2 = await login_headers(client, "reader2@test.local", DEFAULT_PASSWORD)

    # Экземпляр выдан r1, поэтому бронь r2 на ту же книгу встаёт в очередь waiting.
    one(
        owner_db,
        "SELECT issue_loan(%s, %s, %s)",
        world["copy_id"],
        world["r1"],
        world["employee_id"],
    )
    created = await client.post(
        f"{PREFIX}/reservations", headers=headers2, json={"book_id": world["book_id"]}
    )
    assert created.status_code == 201, created.text
    reservation = created.json()
    reservation_id = reservation["reservation_id"]
    assert reservation["reader_id"] == world["r2"]
    assert reservation["status"] == "waiting"
    assert reservation["book_title"] == "Тестовая книга"

    duplicate = await client.post(
        f"{PREFIX}/reservations", headers=headers2, json={"book_id": world["book_id"]}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "reservation_not_allowed"

    # Читатель с активной выдачей этой книги не может её забронировать.
    own_loan_conflict = await client.post(
        f"{PREFIX}/reservations", headers=headers1, json={"book_id": world["book_id"]}
    )
    assert own_loan_conflict.status_code == 409

    list1 = await client.get(f"{PREFIX}/reservations", headers=headers1)
    assert list1.json()["total"] == 0
    list2 = await client.get(f"{PREFIX}/reservations", headers=headers2)
    assert list2.json()["total"] == 1
    assert list2.json()["items"][0]["reservation_id"] == reservation_id

    # Чужую бронь отменить нельзя (404, чтобы не раскрывать её существование).
    foreign_cancel = await client.post(f"{PREFIX}/reservations/{reservation_id}/cancel", headers=headers1)
    assert foreign_cancel.status_code == 404

    cancelled = await client.post(f"{PREFIX}/reservations/{reservation_id}/cancel", headers=headers2)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["closed_at"] is not None

    missing = await client.post(f"{PREFIX}/reservations/{reservation_id}/cancel", headers=headers2)
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "reservation_not_active"
