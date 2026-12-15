"""Тесты /health, аутентификации, авторизации и единого формата ошибок."""

from __future__ import annotations

from tests.conftest import DEFAULT_PASSWORD


async def test_health_ok(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


async def test_login_me_and_last_login(client, owner_db, password_hash):
    from tests.helpers import seed_staff

    staff = seed_staff(owner_db, password_hash, login="librarian@test.local", role="librarian")

    response = await client.post(
        "/api/v1/auth/login",
        json={"login": "librarian@test.local", "password": DEFAULT_PASSWORD},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]
    assert body["user"] == {
        "user_id": staff["user_id"],
        "login": "librarian@test.local",
        "role": "librarian",
        "reader_id": None,
        "employee_id": staff["employee_id"],
    }

    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["login"] == "librarian@test.local"

    last_login = owner_db.execute(
        "SELECT last_login_at FROM user_accounts WHERE user_id = %s", (staff["user_id"],)
    ).fetchone()[0]
    assert last_login is not None


async def test_login_accepts_login_case_insensitive(client, owner_db, password_hash):
    from tests.helpers import seed_staff

    seed_staff(owner_db, password_hash, login="Admin@Test.Local", role="admin")
    response = await client.post(
        "/api/v1/auth/login",
        json={"login": "admin@test.local", "password": DEFAULT_PASSWORD},
    )
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "admin"


async def test_login_wrong_password_inactive_and_unknown(client, owner_db, password_hash):
    from tests.helpers import seed_staff

    seed_staff(owner_db, password_hash, login="active@test.local", role="librarian")
    seed_staff(owner_db, password_hash, login="disabled@test.local", role="librarian", is_active=False)

    wrong = await client.post(
        "/api/v1/auth/login",
        json={"login": "active@test.local", "password": "wrong-password"},
    )
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "invalid_credentials"
    assert wrong.headers.get("www-authenticate") == "Bearer"

    disabled = await client.post(
        "/api/v1/auth/login",
        json={"login": "disabled@test.local", "password": DEFAULT_PASSWORD},
    )
    assert disabled.status_code == 401
    assert disabled.json()["error"]["code"] == "invalid_credentials"

    unknown = await client.post(
        "/api/v1/auth/login",
        json={"login": "nobody@test.local", "password": DEFAULT_PASSWORD},
    )
    assert unknown.status_code == 401
    assert unknown.json()["error"]["code"] == "invalid_credentials"


async def test_protected_routes_require_auth_and_roles(client, owner_db, password_hash):
    from tests.helpers import login_headers, seed_reader

    payload = {"name": "Новое издательство"}

    no_token = await client.post("/api/v1/publishers", json=payload)
    assert no_token.status_code == 401
    assert no_token.json()["error"]["code"] == "not_authenticated"

    bad_token = await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-real-token"})
    assert bad_token.status_code == 401
    assert bad_token.json()["error"]["code"] == "invalid_token"

    seed_reader(owner_db, password_hash, login="reader@test.local")
    reader_headers = await login_headers(client, "reader@test.local", DEFAULT_PASSWORD)

    me = await client.get("/api/v1/auth/me", headers=reader_headers)
    assert me.status_code == 200
    assert me.json()["role"] == "reader"
    assert me.json()["reader_id"] is not None

    forbidden = await client.post("/api/v1/publishers", json=payload, headers=reader_headers)
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "forbidden"

    # Чтение каталога доступно без аутентификации.
    public_list = await client.get("/api/v1/publishers")
    assert public_list.status_code == 200


async def test_inactive_reader_cannot_login(client, owner_db, password_hash):
    from tests.helpers import seed_reader

    seed_reader(owner_db, password_hash, login="inactive-reader@test.local", is_active=False)
    response = await client.post(
        "/api/v1/auth/login",
        json={"login": "inactive-reader@test.local", "password": DEFAULT_PASSWORD},
    )
    assert response.status_code == 401


async def test_validation_error_envelope(client, librarian_headers):
    response = await client.post(
        "/api/v1/publishers",
        json={"name": "Издательство", "website": "not-a-url"},
        headers=librarian_headers,
    )
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert isinstance(body["error"]["details"], list)
    assert any(item["loc"][-1] == "website" for item in body["error"]["details"])
