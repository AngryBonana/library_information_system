"""Администрирование: сотрудники, учётные записи, аудит и смена пароля."""

from __future__ import annotations

from tests.conftest import DEFAULT_PASSWORD
from tests.helpers import login_headers, seed_reader

ADMIN_PREFIX = "/api/v1/admin"


def employee_payload(**overrides):
    payload = {
        "personnel_number": "EMP-900001",
        "last_name": "Петров",
        "first_name": "Пётр",
        "middle_name": "Петрович",
        "email": "petrov@library.local",
        "position": "Библиотекарь",
    }
    payload.update(overrides)
    return payload


async def test_admin_routes_require_admin(client, librarian_headers, owner_db, password_hash):
    seed_reader(owner_db, password_hash, login="reader@test.local")

    assert (await client.get(f"{ADMIN_PREFIX}/employees")).status_code == 401
    assert (await client.get(f"{ADMIN_PREFIX}/employees", headers=librarian_headers)).status_code == 403
    assert (await client.get(f"{ADMIN_PREFIX}/audit", headers=librarian_headers)).status_code == 403
    assert (
        await client.post(f"{ADMIN_PREFIX}/accounts", headers=librarian_headers, json={})
    ).status_code == 403
    headers = await login_headers(client, "reader@test.local", DEFAULT_PASSWORD)
    assert (await client.get(f"{ADMIN_PREFIX}/accounts", headers=headers)).status_code == 403


async def test_employee_crud_and_validation(client, admin_headers):
    created = await client.post(f"{ADMIN_PREFIX}/employees", headers=admin_headers, json=employee_payload())
    assert created.status_code == 201, created.text
    employee = created.json()
    assert employee["personnel_number"] == "EMP-900001"
    assert employee["hired_at"]
    employee_id = employee["employee_id"]

    listed = await client.get(
        f"{ADMIN_PREFIX}/employees",
        headers=admin_headers,
        params={"q": "Петров", "dismissed": False, "sort": "last_name", "order": "desc"},
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["employee_id"] == employee_id

    invalid = await client.post(
        f"{ADMIN_PREFIX}/employees",
        headers=admin_headers,
        json=employee_payload(
            personnel_number="EMP-900002",
            hired_at="2025-05-10",
            dismissed_at="2025-05-01",
        ),
    )
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"

    patched = await client.patch(
        f"{ADMIN_PREFIX}/employees/{employee_id}",
        headers=admin_headers,
        json={"position": "Старший библиотекарь", "dismissed_at": "2027-01-15"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["position"] == "Старший библиотекарь"
    assert patched.json()["dismissed_at"] == "2027-01-15"

    dismissed = await client.get(
        f"{ADMIN_PREFIX}/employees", headers=admin_headers, params={"dismissed": True}
    )
    assert dismissed.json()["total"] == 1

    deleted = await client.delete(f"{ADMIN_PREFIX}/employees/{employee_id}", headers=admin_headers)
    assert deleted.status_code == 204
    missing = await client.get(f"{ADMIN_PREFIX}/employees/{employee_id}", headers=admin_headers)
    assert missing.status_code == 404


async def test_accounts_lifecycle_reset_and_password_change(client, admin_headers, owner_db, password_hash):
    reader = seed_reader(owner_db, password_hash, login="cabinet-reader@test.local", with_account=False)
    created = await client.post(f"{ADMIN_PREFIX}/employees", headers=admin_headers, json=employee_payload())
    employee_id = created.json()["employee_id"]

    payload = {
        "login": "new-reader@test.local",
        "password": "Initial-pass-1",
        "role": "reader",
        "reader_id": reader["reader_id"],
    }
    created_account = await client.post(f"{ADMIN_PREFIX}/accounts", headers=admin_headers, json=payload)
    assert created_account.status_code == 201, created_account.text
    account = created_account.json()
    assert "password_hash" not in account
    assert account["reader_id"] == reader["reader_id"]
    user_id = account["user_id"]

    duplicate = await client.post(f"{ADMIN_PREFIX}/accounts", headers=admin_headers, json=payload)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"

    wrong_link = await client.post(
        f"{ADMIN_PREFIX}/accounts",
        headers=admin_headers,
        json={
            "login": "bad-link@test.local",
            "password": "Initial-pass-1",
            "role": "reader",
            "reader_id": reader["reader_id"],
            "employee_id": employee_id,
        },
    )
    assert wrong_link.status_code == 422

    login = await client.post(
        "/api/v1/auth/login",
        json={"login": "new-reader@test.local", "password": "Initial-pass-1"},
    )
    assert login.status_code == 200
    assert login.json()["user"]["role"] == "reader"

    deactivated = await client.patch(
        f"{ADMIN_PREFIX}/accounts/{user_id}", headers=admin_headers, json={"is_active": False}
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["is_active"] is False
    blocked_login = await client.post(
        "/api/v1/auth/login",
        json={"login": "new-reader@test.local", "password": "Initial-pass-1"},
    )
    assert blocked_login.status_code == 401

    role_change_invalid = await client.patch(
        f"{ADMIN_PREFIX}/accounts/{user_id}",
        headers=admin_headers,
        json={"is_active": True, "role": "librarian"},
    )
    assert role_change_invalid.status_code == 422
    reactivated = await client.patch(
        f"{ADMIN_PREFIX}/accounts/{user_id}", headers=admin_headers, json={"is_active": True}
    )
    assert reactivated.status_code == 200
    assert reactivated.json()["is_active"] is True

    reset = await client.post(
        f"{ADMIN_PREFIX}/accounts/{user_id}/reset-password",
        headers=admin_headers,
        json={"new_password": "Reset-pass-2"},
    )
    assert reset.status_code == 204

    old_login = await client.post(
        "/api/v1/auth/login",
        json={"login": "new-reader@test.local", "password": "Initial-pass-1"},
    )
    assert old_login.status_code == 401
    new_login = await client.post(
        "/api/v1/auth/login",
        json={"login": "new-reader@test.local", "password": "Reset-pass-2"},
    )
    assert new_login.status_code == 200
    headers = {"Authorization": f"Bearer {new_login.json()['access_token']}"}

    wrong_current = await client.post(
        "/api/v1/auth/password",
        headers=headers,
        json={"current_password": "nope", "new_password": "Changed-pass-3"},
    )
    assert wrong_current.status_code == 400
    assert wrong_current.json()["error"]["code"] == "invalid_current_password"
    changed = await client.post(
        "/api/v1/auth/password",
        headers=headers,
        json={"current_password": "Reset-pass-2", "new_password": "Changed-pass-3"},
    )
    assert changed.status_code == 204
    assert (
        await client.post(
            "/api/v1/auth/login",
            json={"login": "new-reader@test.local", "password": "Reset-pass-2"},
        )
    ).status_code == 401
    assert (
        await client.post(
            "/api/v1/auth/login",
            json={"login": "new-reader@test.local", "password": "Changed-pass-3"},
        )
    ).status_code == 200

    # Собственную учётную запись администратора нельзя деактивировать или сменить ей роль.
    own = await client.get(
        f"{ADMIN_PREFIX}/accounts", headers=admin_headers, params={"q": "admin@test.local"}
    )
    own_id = own.json()["items"][0]["user_id"]
    self_deactivate = await client.patch(
        f"{ADMIN_PREFIX}/accounts/{own_id}",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert self_deactivate.status_code == 409
    assert self_deactivate.json()["error"]["code"] == "cannot_deactivate_self"
    self_role = await client.patch(
        f"{ADMIN_PREFIX}/accounts/{own_id}",
        headers=admin_headers,
        json={"role": "librarian"},
    )
    assert self_role.status_code == 409
    assert self_role.json()["error"]["code"] == "cannot_change_own_role"


async def test_audit_api_filters_and_pagination(client, admin_headers, owner_db, password_hash):
    reader = seed_reader(owner_db, password_hash, login="audit-reader@test.local")
    patched = await client.patch(
        f"/api/v1/readers/{reader['reader_id']}",
        headers=admin_headers,
        json={"last_name": "Изменёнов"},
    )
    assert patched.status_code == 200

    response = await client.get(
        f"{ADMIN_PREFIX}/audit",
        headers=admin_headers,
        params={
            "entity_name": "readers",
            "entity_id": reader["reader_id"],
            "operation": "UPDATE",
            "page_size": 5,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["new_data"]["last_name"] == "Изменёнов"
    assert body["items"][0]["app_user_id"] is not None

    all_entities = await client.get(
        f"{ADMIN_PREFIX}/audit",
        headers=admin_headers,
        params={"entity_name": "readers", "page": 1, "page_size": 1},
    )
    assert all_entities.json()["total"] >= 2  # INSERT при seed_reader и UPDATE через API
    assert all_entities.json()["pages"] == all_entities.json()["total"]

    future = await client.get(
        f"{ADMIN_PREFIX}/audit",
        headers=admin_headers,
        params={"changed_from": "2999-01-01T00:00:00Z"},
    )
    assert future.status_code == 200
    assert future.json()["total"] == 0

    bad_range = await client.get(
        f"{ADMIN_PREFIX}/audit",
        headers=admin_headers,
        params={
            "changed_from": "2026-02-01T00:00:00Z",
            "changed_to": "2026-01-01T00:00:00Z",
        },
    )
    assert bad_range.status_code == 422
