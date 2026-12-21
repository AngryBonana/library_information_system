"""Интеграционные тесты REST API каталога и физического фонда."""

from __future__ import annotations


async def _create_refs(client, headers):
    publisher = (
        await client.post(
            "/api/v1/publishers",
            json={"name": "Эксмо", "city": "Москва", "website": "https://eksmo.example"},
            headers=headers,
        )
    ).json()
    category = (
        await client.post(
            "/api/v1/categories",
            json={"name": "Фантастика", "description": "Фантастика и фэнтези"},
            headers=headers,
        )
    ).json()
    author1 = (
        await client.post(
            "/api/v1/authors",
            json={"last_name": "Иванов", "first_name": "Иван", "middle_name": "Иванович"},
            headers=headers,
        )
    ).json()
    author2 = (
        await client.post(
            "/api/v1/authors",
            json={"last_name": "Петров", "first_name": "Пётр"},
            headers=headers,
        )
    ).json()
    return {
        "publisher": publisher,
        "category": category,
        "author1": author1,
        "author2": author2,
    }


async def _create_book(
    client, headers, refs, *, title="Звёздный путь", year=2020, isbn=None, author_ids=None
):
    payload = {
        "title": title,
        "subtitle": "роман",
        "isbn": isbn,
        "publication_year": year,
        "language_code": "ru",
        "publisher_id": refs["publisher"]["publisher_id"],
        "category_id": refs["category"]["category_id"],
        "pages": 320,
        "description": "Тестовое описание",
        "author_ids": author_ids or [refs["author1"]["author_id"]],
    }
    response = await client.post("/api/v1/books", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


async def test_catalog_crud_flow(client, librarian_headers, owner_db):
    refs = await _create_refs(client, librarian_headers)
    publisher_id = refs["publisher"]["publisher_id"]
    category_id = refs["category"]["category_id"]
    author1_id = refs["author1"]["author_id"]
    author2_id = refs["author2"]["author_id"]

    book = await _create_book(
        client, librarian_headers, refs, isbn="978-5-00111-001-1", author_ids=[author1_id, author2_id]
    )
    book_id = book["book_id"]
    assert book["title"] == "Звёздный путь"
    assert book["publisher"] == {"publisher_id": publisher_id, "name": "Эксмо"}
    assert book["category"] == {"category_id": category_id, "name": "Фантастика"}
    assert [author["author_id"] for author in book["authors"]] == [author1_id, author2_id]
    assert book["copies_total"] == 0
    assert book["copies_available"] == 0

    fetched = await client.get(f"/api/v1/books/{book_id}")
    assert fetched.status_code == 200
    assert fetched.json()["isbn"] == "978-5-00111-001-1"

    # PATCH книги: меняем название и порядок авторов.
    patched = await client.patch(
        f"/api/v1/books/{book_id}",
        json={"title": "Звёздный путь: издание второе", "author_ids": [author2_id, author1_id]},
        headers=librarian_headers,
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["title"] == "Звёздный путь: издание второе"
    assert [author["author_id"] for author in body["authors"]] == [author2_id, author1_id]

    # Экземпляр книги.
    copy_resp = await client.post(
        f"/api/v1/books/{book_id}/copies",
        json={
            "inventory_number": "INV-2026-0001",
            "barcode": "BC-2026-0001",
            "shelf_location": "Абонемент, стеллаж 1",
            "copy_condition": "new",
            "replacement_price": "750.50",
        },
        headers=librarian_headers,
    )
    assert copy_resp.status_code == 201, copy_resp.text
    copy = copy_resp.json()
    copy_id = copy["copy_id"]
    assert copy["book_title"] == "Звёздный путь: издание второе"
    assert copy["status"] == "available"

    book_after_copy = (await client.get(f"/api/v1/books/{book_id}")).json()
    assert book_after_copy["copies_total"] == 1
    assert book_after_copy["copies_available"] == 1

    copy_patch = await client.patch(
        f"/api/v1/copies/{copy_id}",
        json={"shelf_location": "Читальный зал", "copy_condition": "worn", "replacement_price": 600},
        headers=librarian_headers,
    )
    assert copy_patch.status_code == 200
    assert copy_patch.json()["copy_condition"] == "worn"

    copies_list = await client.get("/api/v1/copies", params={"q": "INV-2026", "book_id": book_id})
    assert copies_list.status_code == 200
    assert copies_list.json()["total"] == 1

    # Удаление экземпляра и книги.
    deleted_copy = await client.delete(f"/api/v1/copies/{copy_id}", headers=librarian_headers)
    assert deleted_copy.status_code == 204
    assert (await client.get(f"/api/v1/copies/{copy_id}")).status_code == 404

    deleted_book = await client.delete(f"/api/v1/books/{book_id}", headers=librarian_headers)
    assert deleted_book.status_code == 204
    assert (await client.get(f"/api/v1/books/{book_id}")).status_code == 404

    # Справочники после удаления книги больше не используются.
    for resource, item_id in (
        ("publishers", publisher_id),
        ("categories", category_id),
        ("authors", author1_id),
        ("authors", author2_id),
    ):
        response = await client.delete(f"/api/v1/{resource}/{item_id}", headers=librarian_headers)
        assert response.status_code == 204, (resource, response.text)


async def test_books_filters_sort_and_pagination(client, librarian_headers, owner_db):
    refs = await _create_refs(client, librarian_headers)
    publisher2 = (
        await client.post("/api/v1/publishers", json={"name": "АСТ"}, headers=librarian_headers)
    ).json()
    category2 = (
        await client.post("/api/v1/categories", json={"name": "Детективы"}, headers=librarian_headers)
    ).json()

    book_a = await _create_book(
        client, librarian_headers, refs, title="Роман о море", year=1999, isbn="978-5-00111-010-1"
    )
    book_b = await _create_book(
        client,
        librarian_headers,
        refs,
        title="Тайна архива",
        year=2020,
        isbn="978-5-00111-011-8",
        author_ids=[refs["author2"]["author_id"]],
    )
    book_c_resp = await client.post(
        "/api/v1/books",
        json={
            "title": "Роман о горах",
            "publication_year": 2024,
            "publisher_id": publisher2["publisher_id"],
            "category_id": category2["category_id"],
            "language_code": "ru",
            "author_ids": [refs["author2"]["author_id"]],
        },
        headers=librarian_headers,
    )
    assert book_c_resp.status_code == 201, book_c_resp.text
    book_c = book_c_resp.json()

    # У книги A есть свободный экземпляр, у B — выданный, у C экземпляров нет.
    resp_a = await client.post(
        f"/api/v1/books/{book_a['book_id']}/copies",
        json={"inventory_number": "INV-A", "barcode": "BC-A"},
        headers=librarian_headers,
    )
    assert resp_a.status_code == 201
    copy_a = resp_a.json()
    resp_b = await client.post(
        f"/api/v1/books/{book_b['book_id']}/copies",
        json={"inventory_number": "INV-B", "barcode": "BC-B"},
        headers=librarian_headers,
    )
    assert resp_b.status_code == 201
    copy_b = resp_b.json()
    owner_db.execute("UPDATE book_copies SET status = 'loaned' WHERE copy_id = %s", (copy_b["copy_id"],))

    # Пагинация.
    page1 = await client.get(
        "/api/v1/books", params={"page": 1, "page_size": 2, "sort": "book_id", "order": "asc"}
    )
    assert page1.status_code == 200
    envelope = page1.json()
    assert envelope["total"] == 3
    assert envelope["pages"] == 2
    assert envelope["page"] == 1
    assert envelope["page_size"] == 2
    assert [item["book_id"] for item in envelope["items"]] == [book_a["book_id"], book_b["book_id"]]

    page2 = await client.get(
        "/api/v1/books", params={"page": 2, "page_size": 2, "sort": "book_id", "order": "asc"}
    )
    assert [item["book_id"] for item in page2.json()["items"]] == [book_c["book_id"]]

    # Поиск по подстроке без учёта регистра.
    search = await client.get("/api/v1/books", params={"q": "роман о"})
    assert {item["title"] for item in search.json()["items"]} == {"Роман о море", "Роман о горах"}

    # Фильтры по справочникам и году.
    by_author = await client.get("/api/v1/books", params={"author_id": refs["author1"]["author_id"]})
    assert [item["book_id"] for item in by_author.json()["items"]] == [book_a["book_id"]]

    by_publisher = await client.get("/api/v1/books", params={"publisher_id": publisher2["publisher_id"]})
    assert [item["book_id"] for item in by_publisher.json()["items"]] == [book_c["book_id"]]

    by_category = await client.get("/api/v1/books", params={"category_id": refs["category"]["category_id"]})
    assert {item["book_id"] for item in by_category.json()["items"]} == {
        book_a["book_id"],
        book_b["book_id"],
    }

    by_year = await client.get("/api/v1/books", params={"year_from": 2000, "year_to": 2021})
    assert [item["book_id"] for item in by_year.json()["items"]] == [book_b["book_id"]]

    # Фильтр доступности.
    available = await client.get("/api/v1/books", params={"available": "true"})
    assert [item["book_id"] for item in available.json()["items"]] == [book_a["book_id"]]
    assert available.json()["items"][0]["copies_available"] == 1

    unavailable = await client.get("/api/v1/books", params={"available": "false"})
    assert {item["book_id"] for item in unavailable.json()["items"]} == {
        book_b["book_id"],
        book_c["book_id"],
    }

    # Сортировка по году.
    sorted_books = await client.get("/api/v1/books", params={"sort": "publication_year", "order": "asc"})
    assert [item["publication_year"] for item in sorted_books.json()["items"]] == [1999, 2020, 2024]

    # Некорректный диапазон годов.
    bad_range = await client.get("/api/v1/books", params={"year_from": 2024, "year_to": 2000})
    assert bad_range.status_code == 422
    assert bad_range.json()["error"]["code"] == "validation_error"

    # Фильтры списка экземпляров.
    copies_status = await client.get("/api/v1/copies", params={"status": "loaned"})
    assert [item["copy_id"] for item in copies_status.json()["items"]] == [copy_b["copy_id"]]
    copies_q = await client.get("/api/v1/copies", params={"q": "INV-A"})
    assert [item["copy_id"] for item in copies_q.json()["items"]] == [copy_a["copy_id"]]


async def test_catalog_errors_and_conflicts(client, librarian_headers, admin_headers, owner_db):
    refs = await _create_refs(client, librarian_headers)

    # Дубликат уникального значения.
    dup = await client.post("/api/v1/publishers", json={"name": "Эксмо"}, headers=librarian_headers)
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "conflict"
    assert dup.json()["error"]["details"]["constraint"] == "publishers_name_uq"

    # Ссылка на несуществующее издательство.
    bad_ref = await client.post(
        "/api/v1/books",
        json={
            "title": "Книга",
            "publication_year": 2020,
            "publisher_id": 999999,
            "category_id": refs["category"]["category_id"],
            "author_ids": [refs["author1"]["author_id"]],
        },
        headers=librarian_headers,
    )
    assert bad_ref.status_code == 422
    assert bad_ref.json()["error"]["code"] == "reference_not_found"
    assert bad_ref.json()["error"]["details"]["field"] == "publisher_id"

    # Повторяющиеся авторы.
    dup_authors = await client.post(
        "/api/v1/books",
        json={
            "title": "Книга",
            "publication_year": 2020,
            "publisher_id": refs["publisher"]["publisher_id"],
            "category_id": refs["category"]["category_id"],
            "author_ids": [refs["author1"]["author_id"], refs["author1"]["author_id"]],
        },
        headers=librarian_headers,
    )
    assert dup_authors.status_code == 422

    book = await _create_book(client, librarian_headers, refs, title="Первая книга", isbn="978-5-00111-020-8")
    dup_isbn = await client.post(
        "/api/v1/books",
        json={
            "title": "Вторая книга",
            "publication_year": 2020,
            "isbn": "978-5-00111-020-8",
            "publisher_id": refs["publisher"]["publisher_id"],
            "category_id": refs["category"]["category_id"],
            "author_ids": [refs["author1"]["author_id"]],
        },
        headers=librarian_headers,
    )
    assert dup_isbn.status_code == 409
    assert dup_isbn.json()["error"]["details"]["constraint"] == "books_isbn_uq"

    # Нельзя удалить издательство, на которое ссылается книга.
    delete_publisher = await client.delete(
        f"/api/v1/publishers/{refs['publisher']['publisher_id']}", headers=librarian_headers
    )
    assert delete_publisher.status_code == 409
    assert delete_publisher.json()["error"]["code"] == "reference_violation"

    # Обязательное поле нельзя обнулить через PATCH.
    patch_null = await client.patch(
        f"/api/v1/books/{book['book_id']}",
        json={"title": None},
        headers=librarian_headers,
    )
    assert patch_null.status_code == 422
    assert patch_null.json()["error"]["code"] == "validation_error"

    # Экземпляр в статусе loaned удалить нельзя.
    copy_resp = await client.post(
        f"/api/v1/books/{book['book_id']}/copies",
        json={"inventory_number": "INV-CONFLICT", "barcode": "BC-CONFLICT"},
        headers=librarian_headers,
    )
    copy_id = copy_resp.json()["copy_id"]
    owner_db.execute("UPDATE book_copies SET status = 'loaned' WHERE copy_id = %s", (copy_id,))
    delete_copy = await client.delete(f"/api/v1/copies/{copy_id}", headers=librarian_headers)
    assert delete_copy.status_code == 409
    assert delete_copy.json()["error"]["code"] == "copy_in_use"

    # Роль admin также может изменять каталог.
    admin_category = await client.post(
        "/api/v1/categories", json={"name": "Администраторская категория"}, headers=admin_headers
    )
    assert admin_category.status_code == 201

    # 404 в едином формате.
    missing = await client.get("/api/v1/books/999999")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"

    # NotFound для методов PATCH/DELETE.
    missing_patch = await client.patch(
        "/api/v1/publishers/999999", json={"name": "Нет"}, headers=librarian_headers
    )
    assert missing_patch.status_code == 404
