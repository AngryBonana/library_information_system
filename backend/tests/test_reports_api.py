"""Отчётные API: роли, представления, MV, фильтры и пустые данные."""

from __future__ import annotations

from tests.helpers import seed_catalog, seed_reader, seed_staff

PREFIX = "/api/v1/reports"


def one(db, sql, *args):
    return db.execute(sql, args).fetchone()[0]


def seed_report_world(owner_db, password_hash):
    ids = seed_catalog(owner_db)
    staff = seed_staff(owner_db, password_hash, login="emp@test.local")
    r1 = seed_reader(owner_db, password_hash, login="r1@test.local")
    r2 = seed_reader(owner_db, password_hash, login="r2@test.local")
    ids.update(employee_id=staff["employee_id"], r1=r1["reader_id"], r2=r2["reader_id"])

    # Второй автор той же книги: проверяем отсутствие двойного счёта в M:N.
    author2 = one(
        owner_db,
        "INSERT INTO authors (last_name, first_name, country) "
        "VALUES ('Сидоров', 'Сидор', 'Россия') RETURNING author_id",
    )
    owner_db.execute(
        "INSERT INTO book_authors (book_id, author_id, author_order) VALUES (%s, %s, 2)",
        (ids["book_id"], author2),
    )
    # Вторая книга без выдач — для сортировки/пагинации рейтинга.
    book2 = one(
        owner_db,
        "INSERT INTO books (title, publication_year, publisher_id, category_id) "
        "VALUES ('Альфа-книга', 2021, %s, %s) RETURNING book_id",
        ids["publisher_id"],
        ids["category_id"],
    )
    ids["book2_id"] = book2

    copy2 = one(
        owner_db,
        "INSERT INTO book_copies (book_id, inventory_number, barcode) "
        "VALUES (%s, 'INV-REP-0002', 'BC-REP-0002') RETURNING copy_id",
        ids["book_id"],
    )
    ids["copy2_id"] = copy2

    overdue_loan = one(
        owner_db,
        "SELECT issue_loan(%s, %s, %s)",
        ids["copy_id"],
        ids["r1"],
        ids["employee_id"],
    )
    owner_db.execute(
        "UPDATE loans SET issued_at = now() - interval '13 days', "
        "due_at = now() - interval '3 days' WHERE loan_id = %s",
        (overdue_loan,),
    )
    returned_loan = one(
        owner_db,
        "SELECT issue_loan(%s, %s, %s)",
        copy2,
        ids["r2"],
        ids["employee_id"],
    )
    owner_db.execute(
        "UPDATE loans SET issued_at = now() - interval '13 days', "
        "due_at = now() - interval '3 days' WHERE loan_id = %s",
        (returned_loan,),
    )
    one(owner_db, "SELECT return_loan(%s, %s, 'good')", returned_loan, ids["employee_id"])
    ids["overdue_loan_id"] = overdue_loan
    ids["returned_loan_id"] = returned_loan
    ids["fine_id"] = one(owner_db, "SELECT fine_id FROM fines WHERE loan_id = %s", returned_loan)
    return ids


async def test_reports_role_access_and_refresh(client, admin_headers, librarian_headers):
    assert (await client.get(f"{PREFIX}/summary")).status_code == 401
    assert (await client.get(f"{PREFIX}/summary", headers=librarian_headers)).status_code == 200
    assert (await client.get(f"{PREFIX}/popular-books", headers=librarian_headers)).status_code == 200
    forbidden = await client.post(f"{PREFIX}/refresh", headers=librarian_headers)
    assert forbidden.status_code == 403

    refreshed = await client.post(f"{PREFIX}/refresh", headers=admin_headers)
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["refreshed_at"]


async def test_reports_on_empty_database(client, librarian_headers):
    summary = await client.get(f"{PREFIX}/summary", headers=librarian_headers)
    assert summary.status_code == 200
    body = summary.json()
    assert body["books_total"] == 0
    assert body["copies_total"] == 0
    assert body["active_loans"] == 0
    assert float(body["unpaid_fines_total"]) == 0.0
    assert (await client.get(f"{PREFIX}/fund", headers=librarian_headers)).json() == []
    books = await client.get(f"{PREFIX}/popular-books", headers=librarian_headers)
    assert books.status_code == 200
    assert books.json()["total"] == 0
    authors = await client.get(f"{PREFIX}/popular-authors", headers=librarian_headers)
    assert authors.status_code == 200
    assert authors.json() == []
    overdue = await client.get(f"{PREFIX}/overdue", headers=librarian_headers)
    assert overdue.status_code == 200
    assert overdue.json()["total"] == 0
    debtors = await client.get(f"{PREFIX}/debtors", headers=librarian_headers)
    assert debtors.status_code == 200
    assert debtors.json()["total"] == 0
    efficiency = await client.get(f"{PREFIX}/reservations", headers=librarian_headers)
    assert efficiency.status_code == 200
    assert efficiency.json()["total"] == 0
    assert float(efficiency.json()["conversion_rate"]) == 0.0
    monthly = await client.get(f"{PREFIX}/monthly", headers=librarian_headers, params={"months": 120})
    assert monthly.status_code == 200
    for row in monthly.json():
        assert row["loans_issued"] == 0
        assert row["loans_returned"] == 0


async def test_summary_fund_overdue_debtors_and_authors(client, librarian_headers, owner_db, password_hash):
    world = seed_report_world(owner_db, password_hash)

    summary = (await client.get(f"{PREFIX}/summary", headers=librarian_headers)).json()
    assert summary["books_total"] == 2
    assert summary["copies_total"] == 2
    assert summary["copies_available"] == 1
    assert summary["copies_loaned"] == 1
    assert summary["active_loans"] == 1
    assert summary["overdue_loans"] == 1
    assert summary["readers_active"] == 2
    assert summary["unpaid_fines_count"] == 1
    assert float(summary["unpaid_fines_total"]) == 15.0

    fund = await client.get(f"{PREFIX}/fund", headers=librarian_headers)
    assert fund.status_code == 200
    row = fund.json()[0]
    assert row["category_id"] == world["category_id"]
    assert row["books_count"] == 2
    assert row["copies_total"] == 2
    assert row["copies_available"] == 1
    assert row["copies_loaned"] == 1
    assert float(row["available_share"]) == 0.5
    filtered = await client.get(f"{PREFIX}/fund", headers=librarian_headers, params={"category_id": 999999})
    assert filtered.json() == []

    overdue = await client.get(f"{PREFIX}/overdue", headers=librarian_headers)
    assert overdue.status_code == 200
    assert overdue.json()["total"] == 1
    item = overdue.json()["items"][0]
    assert item["loan_id"] == world["overdue_loan_id"]
    assert item["reader_id"] == world["r1"]
    assert item["book_id"] == world["book_id"]
    assert item["days_overdue"] == 3
    assert float(item["daily_fine"]) == 5.0
    assert float(item["potential_fine"]) == 15.0
    no_overdue = await client.get(f"{PREFIX}/overdue", headers=librarian_headers, params={"min_days": 4})
    assert no_overdue.json()["total"] == 0

    debtors = await client.get(f"{PREFIX}/debtors", headers=librarian_headers)
    assert debtors.status_code == 200
    assert debtors.json()["total"] == 1
    debtor = debtors.json()["items"][0]
    assert debtor["reader_id"] == world["r2"]
    assert float(debtor["unpaid_fines_total"]) == 15.0
    assert debtor["has_unpaid_fines"] is True
    assert debtor["exceeds_unpaid_limit"] is False
    over_limit = await client.get(
        f"{PREFIX}/debtors", headers=librarian_headers, params={"only_over_limit": True}
    )
    assert over_limit.json()["total"] == 0
    owner_db.execute("UPDATE fines SET amount = 350.00 WHERE fine_id = %s", (world["fine_id"],))
    over_limit = await client.get(
        f"{PREFIX}/debtors", headers=librarian_headers, params={"only_over_limit": True}
    )
    assert over_limit.json()["total"] == 1
    assert over_limit.json()["items"][0]["exceeds_unpaid_limit"] is True

    authors = await client.get(f"{PREFIX}/popular-authors", headers=librarian_headers)
    assert authors.status_code == 200
    items = authors.json()
    assert len(items) == 2
    assert {item["author_name"] for item in items} == {
        "Иванов Иван Иванович",
        "Сидоров Сидор",
    }
    assert all(item["books_count"] == 1 for item in items)
    assert all(item["loans_count"] == 2 for item in items)
    old = await client.get(
        f"{PREFIX}/popular-authors", headers=librarian_headers, params={"days": 1, "limit": 5}
    )
    assert all(item["loans_count"] == 0 for item in old.json())


async def test_popular_books_mv_filters_and_monthly_stats(
    client, admin_headers, librarian_headers, owner_db, password_hash
):
    world = seed_report_world(owner_db, password_hash)

    # До обновления MV рейтинг пуст, после refresh появляются обе книги.
    before = await client.get(f"{PREFIX}/popular-books", headers=librarian_headers)
    assert before.json()["total"] == 0
    refreshed = await client.post(f"{PREFIX}/refresh", headers=admin_headers)
    assert refreshed.status_code == 200

    listed = await client.get(
        f"{PREFIX}/popular-books",
        headers=librarian_headers,
        params={"sort": "total_loans", "order": "desc"},
    )
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] == 2
    assert body["pages"] == 1
    top = body["items"][0]
    assert top["book_id"] == world["book_id"]
    assert top["total_loans"] == 2
    assert top["loans_last_90_days"] == 2
    assert top["active_loans"] == 1
    assert "Иванов" in top["authors"] and "Сидоров" in top["authors"]
    assert body["items"][1]["book_id"] == world["book2_id"]
    assert body["items"][1]["total_loans"] == 0

    by_title = await client.get(
        f"{PREFIX}/popular-books",
        headers=librarian_headers,
        params={"sort": "title", "order": "asc", "page_size": 1, "page": 1},
    )
    assert by_title.json()["items"][0]["title"] == "Альфа-книга"
    assert by_title.json()["pages"] == 2
    second_page = await client.get(
        f"{PREFIX}/popular-books",
        headers=librarian_headers,
        params={"sort": "title", "order": "asc", "page_size": 1, "page": 2},
    )
    assert second_page.json()["items"][0]["book_id"] == world["book_id"]

    searched = await client.get(f"{PREFIX}/popular-books", headers=librarian_headers, params={"q": "Сидоров"})
    assert searched.json()["total"] == 1
    by_category = await client.get(
        f"{PREFIX}/popular-books",
        headers=librarian_headers,
        params={"category_name": "Тестовая категория"},
    )
    assert by_category.json()["total"] == 2
    empty = await client.get(
        f"{PREFIX}/popular-books", headers=librarian_headers, params={"q": "несуществующая"}
    )
    assert empty.json()["total"] == 0

    monthly = await client.get(f"{PREFIX}/monthly", headers=librarian_headers, params={"months": 120})
    assert monthly.status_code == 200
    rows = monthly.json()
    assert sum(row["loans_issued"] for row in rows) == 2
    assert sum(row["loans_returned"] for row in rows) == 1
    assert sum(row["fines_assessed_count"] for row in rows) == 1
    assert sum(float(row["fines_assessed_amount"]) for row in rows) == 15.0
    assert [row["month"] for row in rows] == sorted(row["month"] for row in rows)


async def test_reservation_efficiency(client, librarian_headers, owner_db, password_hash):
    world = seed_report_world(owner_db, password_hash)
    # waiting
    owner_db.execute(
        "INSERT INTO reservations (reader_id, book_id, status, created_at) "
        "VALUES (%s, %s, 'waiting', now() - interval '1 hour')",
        (world["r1"], world["book2_id"]),
    )
    # cancelled
    owner_db.execute(
        "INSERT INTO reservations (reader_id, book_id, status, created_at, closed_at) "
        "VALUES (%s, %s, 'cancelled', now() - interval '2 hours', now() - interval '1 hour')",
        (world["r2"], world["book2_id"]),
    )
    # fulfilled
    owner_db.execute(
        "INSERT INTO reservations (reader_id, book_id, status, created_at, ready_at, "
        "expires_at, closed_at, ready_copy_id, fulfilled_loan_id) "
        "VALUES (%s, %s, 'fulfilled', now() - interval '5 hours', now() - interval '4 hours', "
        "now() + interval '2 days', now() - interval '1 hour', %s, %s)",
        (
            world["r1"],
            world["book_id"],
            world["copy2_id"],
            world["returned_loan_id"],
        ),
    )
    response = await client.get(f"{PREFIX}/reservations", headers=librarian_headers)
    assert response.status_code == 200, response.text
    row = response.json()
    assert row["total"] == 3
    assert row["waiting"] == 1
    assert row["cancelled"] == 1
    assert row["fulfilled"] == 1
    assert row["expired"] == 0
    assert float(row["conversion_rate"]) == 0.5
    assert float(row["avg_wait_hours_to_ready"]) == 1.0
    assert float(row["avg_wait_hours_to_fulfill"]) == 4.0
