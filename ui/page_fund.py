"""Страница «Управление фондом» (роли librarian и admin).

Реализует CRUD каталога через REST API:
- книги (с авторами), экземпляры фонда;
- справочники: издательства, категории, авторы.

Все изменения выполняются по HTTP; Streamlit не подключается к PostgreSQL.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import streamlit as st

from api_client import ApiError, delete, get, get_all_items, patch, post
from ui_helpers import (
    CONDITION_LABELS,
    STATUS_LABELS,
    author_fio,
    format_api_error,
    is_staff,
    require_auth,
    set_flash,
    show_api_error,
    show_flash,
)

CONDITION_ORDER = ["good", "new", "worn", "damaged"]
STATUS_ORDER = ["all", "available", "loaned", "reserved", "written_off", "lost"]
CONDITION_FILTER_ORDER = ["all", *CONDITION_ORDER]

ADD_BOOK_KEYS = (
    "add_book_title",
    "add_book_subtitle",
    "add_book_isbn",
    "add_book_publication_year",
    "add_book_language_code",
    "add_book_pages",
    "add_book_publisher_id",
    "add_book_category_id",
    "add_book_author_ids",
    "add_book_description",
)

ADD_COPY_KEYS = (
    "add_copy_inventory_number",
    "add_copy_barcode",
    "add_copy_shelf_location",
    "add_copy_condition",
    "add_copy_acquired_at",
    "add_copy_replacement_price",
)

EDIT_COPY_FIELDS = (
    "inventory_number",
    "barcode",
    "shelf_location",
    "copy_condition",
    "acquired_at",
    "replacement_price",
)

EDIT_BOOK_FIELDS = (
    "title",
    "subtitle",
    "isbn",
    "publication_year",
    "language_code",
    "publisher_id",
    "category_id",
    "pages",
    "description",
    "author_ids",
)


def clear_keys(keys: list[str] | tuple[str, ...]) -> None:
    for key in keys:
        st.session_state.pop(key, None)


def collect_payload(
    fields: list[dict[str, Any]], keys: dict[str, str]
) -> tuple[dict[str, Any], list[str]]:
    payload: dict[str, Any] = {}
    missing: list[str] = []
    for field in fields:
        raw = st.session_state.get(keys[field["name"]], "")
        text = str(raw).strip() if raw is not None else ""
        if field.get("required") and not text:
            missing.append(field["label"])
        payload[field["name"]] = text or None
    return payload, missing


def render_pager(page_key: str, envelope: dict[str, Any]) -> None:
    page = int(envelope.get("page", 1))
    pages = int(envelope.get("pages", 0))
    total = int(envelope.get("total", 0))
    left, middle, right = st.columns([1, 2, 1])
    with left:
        if st.button("◀ Назад", key=f"{page_key}_prev", disabled=page <= 1):
            st.session_state[page_key] = max(1, page - 1)
            st.rerun()
    with middle:
        st.caption(f"Страница {page} из {max(pages, 1)} • всего записей: {total}")
    with right:
        if st.button("Вперёд ▶", key=f"{page_key}_next", disabled=page >= pages):
            st.session_state[page_key] = min(pages, page + 1)
            st.rerun()


def handle_api_error_flash(exc: ApiError) -> None:
    set_flash("error", format_api_error(exc))
    st.rerun()


# ---------------------------------------------------------------------------
# Справочники (издательства, категории, авторы)
# ---------------------------------------------------------------------------


def render_reference_manager(
    *,
    key: str,
    endpoint: str,
    id_field: str,
    fields: list[dict[str, Any]],
    label_fn,
    add_title: str,
    list_title: str,
    search_placeholder: str,
) -> None:
    token = require_auth()[0]

    st.subheader(list_title)

    with st.expander(add_title, expanded=False):
        new_keys = {field["name"]: f"ref_{key}_new_{field['name']}" for field in fields}
        with st.form(f"ref_{key}_add_form", clear_on_submit=False):
            columns = st.columns(2)
            for index, field in enumerate(fields):
                with columns[index % 2]:
                    if field.get("widget") == "textarea":
                        st.text_area(field["label"], key=new_keys[field["name"]], height=90)
                    else:
                        st.text_input(
                            field["label"],
                            key=new_keys[field["name"]],
                            placeholder=field.get("placeholder", ""),
                            max_chars=field.get("max_chars"),
                        )
            submitted = st.form_submit_button("Добавить")
        if submitted:
            payload, missing = collect_payload(fields, new_keys)
            if missing:
                st.warning("Заполните обязательные поля: " + ", ".join(missing))
            else:
                try:
                    created = post(endpoint, payload, token=token)
                except ApiError as exc:
                    show_api_error(exc)
                else:
                    clear_keys(list(new_keys.values()))
                    set_flash("success", f"Запись создана (ID {created[id_field]})")
                    st.rerun()

    q = st.text_input("Поиск", key=f"ref_{key}_q", placeholder=search_placeholder).strip()
    try:
        envelope = get(
            endpoint,
            token=token,
            params={"q": q or None, "page": 1, "page_size": 100},
        )
    except ApiError as exc:
        show_api_error(exc)
        return

    items = envelope.get("items", [])
    total = int(envelope.get("total", 0))
    if not items:
        st.info("Записей не найдено.")
        return
    if total > len(items):
        st.caption(f"Показаны первые {len(items)} из {total}. Уточните поиск.")

    items_by_id = {item[id_field]: item for item in items}
    rows = [
        {"ID": item[id_field], **{field["label"]: item.get(field["name"]) or "" for field in fields}}
        for item in items
    ]
    st.dataframe(rows, hide_index=True)

    selected_key = f"ref_{key}_selected"
    ids = [item[id_field] for item in items]
    if st.session_state.get(selected_key) not in ids:
        st.session_state[selected_key] = ids[0]
    selected_id = st.selectbox(
        "Выберите запись для редактирования или удаления",
        options=ids,
        format_func=lambda item_id: f"#{item_id} — {label_fn(items_by_id[item_id])}",
        key=selected_key,
    )
    item = items_by_id[selected_id]

    edit_prefix = f"ref_{key}_{selected_id}_"
    edit_keys = {field["name"]: edit_prefix + field["name"] for field in fields}
    for field in fields:
        widget_key = edit_keys[field["name"]]
        if widget_key not in st.session_state:
            st.session_state[widget_key] = item.get(field["name"]) or ""

    with st.form(f"ref_{key}_edit_form_{selected_id}"):
        columns = st.columns(2)
        for index, field in enumerate(fields):
            with columns[index % 2]:
                widget_key = edit_keys[field["name"]]
                if field.get("widget") == "textarea":
                    st.text_area(field["label"], key=widget_key, height=90)
                else:
                    st.text_input(
                        field["label"],
                        key=widget_key,
                        max_chars=field.get("max_chars"),
                    )
        saved = st.form_submit_button("Сохранить изменения")
    if saved:
        payload, missing = collect_payload(fields, edit_keys)
        if missing:
            st.warning("Заполните обязательные поля: " + ", ".join(missing))
        else:
            try:
                patch(f"{endpoint}/{selected_id}", payload, token=token)
            except ApiError as exc:
                show_api_error(exc)
            else:
                clear_keys(list(edit_keys.values()))
                set_flash("success", "Изменения сохранены")
                st.rerun()

    confirm_key = f"ref_{key}_confirm_{selected_id}"
    confirmed = st.checkbox("Подтверждаю удаление", key=confirm_key)
    if st.button(
        "Удалить запись",
        key=f"ref_{key}_delete_{selected_id}",
        disabled=not confirmed,
    ):
        try:
            delete(f"{endpoint}/{selected_id}", token=token)
        except ApiError as exc:
            st.session_state.pop(confirm_key, None)
            handle_api_error_flash(exc)
        else:
            st.session_state.pop(selected_key, None)
            st.session_state.pop(confirm_key, None)
            set_flash("success", "Запись удалена")
            st.rerun()


def publishers_tab() -> None:
    render_reference_manager(
        key="publishers",
        endpoint="/api/v1/publishers",
        id_field="publisher_id",
        fields=[
            {
                "name": "name",
                "label": "Название",
                "required": True,
                "max_chars": 200,
                "placeholder": "Например, Эксмо",
            },
            {"name": "city", "label": "Город", "max_chars": 100, "placeholder": "Москва"},
            {
                "name": "website",
                "label": "Сайт (http:// или https://)",
                "max_chars": 255,
                "placeholder": "https://example.com",
            },
        ],
        label_fn=lambda item: item["name"],
        add_title="Добавить издательство",
        list_title="Издательства",
        search_placeholder="Поиск по названию или городу",
    )


def categories_tab() -> None:
    render_reference_manager(
        key="categories",
        endpoint="/api/v1/categories",
        id_field="category_id",
        fields=[
            {
                "name": "name",
                "label": "Название",
                "required": True,
                "max_chars": 100,
                "placeholder": "Например, Фантастика и фэнтези",
            },
            {"name": "description", "label": "Описание", "widget": "textarea"},
        ],
        label_fn=lambda item: item["name"],
        add_title="Добавить категорию",
        list_title="Категории",
        search_placeholder="Поиск по названию",
    )


def authors_tab() -> None:
    render_reference_manager(
        key="authors",
        endpoint="/api/v1/authors",
        id_field="author_id",
        fields=[
            {
                "name": "last_name",
                "label": "Фамилия",
                "required": True,
                "max_chars": 100,
                "placeholder": "Иванов",
            },
            {
                "name": "first_name",
                "label": "Имя",
                "required": True,
                "max_chars": 100,
                "placeholder": "Иван",
            },
            {"name": "middle_name", "label": "Отчество", "max_chars": 100},
            {"name": "country", "label": "Страна", "max_chars": 100},
            {"name": "biography", "label": "Биография", "widget": "textarea"},
        ],
        label_fn=author_fio,
        add_title="Добавить автора",
        list_title="Авторы",
        search_placeholder="Поиск по фамилии, имени или отчеству",
    )


# ---------------------------------------------------------------------------
# Книги
# ---------------------------------------------------------------------------


def load_reference_lists(token: str) -> tuple[dict[int, str], dict[int, str], dict[int, str]] | None:
    try:
        publishers = get_all_items("/api/v1/publishers", token=token)
        categories = get_all_items("/api/v1/categories", token=token)
        authors = get_all_items("/api/v1/authors", token=token)
    except ApiError as exc:
        show_api_error(exc)
        return None
    publisher_names = {item["publisher_id"]: item["name"] for item in publishers}
    category_names = {item["category_id"]: item["name"] for item in categories}
    author_names = {item["author_id"]: author_fio(item) for item in authors}
    return publisher_names, category_names, author_names


def render_add_book_form(
    token: str,
    publisher_names: dict[int, str],
    category_names: dict[int, str],
    author_names: dict[int, str],
) -> None:
    st.subheader("Добавить книгу")
    if not publisher_names or not category_names or not author_names:
        st.info(
            "Для добавления книги сначала создайте хотя бы одно издательство, "
            "категорию и автора на соответствующих вкладках."
        )
        return

    st.session_state.setdefault("add_book_publication_year", 2024)
    st.session_state.setdefault("add_book_language_code", "ru")
    st.session_state.setdefault("add_book_pages", None)

    with st.expander("Новая книга", expanded=False):
        with st.form("add_book_form", clear_on_submit=False):
            row1 = st.columns([2, 2])
            with row1[0]:
                st.text_input("Название *", key="add_book_title", max_chars=300)
            with row1[1]:
                st.text_input("Подзаголовок", key="add_book_subtitle", max_chars=300)

            row2 = st.columns([2, 1, 1, 1])
            with row2[0]:
                st.text_input(
                    "ISBN",
                    key="add_book_isbn",
                    max_chars=20,
                    placeholder="978-5-...",
                )
            with row2[1]:
                st.number_input(
                    "Год издания *",
                    min_value=1400,
                    max_value=2100,
                    step=1,
                    key="add_book_publication_year",
                )
            with row2[2]:
                st.text_input("Язык (код)", key="add_book_language_code", max_chars=3)
            with row2[3]:
                st.number_input(
                    "Страниц",
                    min_value=1,
                    max_value=20000,
                    step=1,
                    placeholder="не указано",
                    key="add_book_pages",
                )

            row3 = st.columns(2)
            with row3[0]:
                if st.session_state.get("add_book_publisher_id") not in publisher_names:
                    st.session_state["add_book_publisher_id"] = next(iter(publisher_names))
                st.selectbox(
                    "Издательство *",
                    options=list(publisher_names),
                    format_func=lambda value: publisher_names[value],
                    key="add_book_publisher_id",
                )
            with row3[1]:
                if st.session_state.get("add_book_category_id") not in category_names:
                    st.session_state["add_book_category_id"] = next(iter(category_names))
                st.selectbox(
                    "Категория *",
                    options=list(category_names),
                    format_func=lambda value: category_names[value],
                    key="add_book_category_id",
                )

            st.multiselect(
                "Авторы * (порядок выбора сохраняется как порядок авторов)",
                options=list(author_names),
                format_func=lambda value: author_names[value],
                key="add_book_author_ids",
            )
            st.text_area("Описание", key="add_book_description", height=80)

            submitted = st.form_submit_button("Добавить книгу", type="primary")

        if submitted:
            title = str(st.session_state.get("add_book_title", "")).strip()
            author_ids = list(st.session_state.get("add_book_author_ids", []))
            if not title:
                st.warning("Укажите название книги.")
            elif not author_ids:
                st.warning("Выберите хотя бы одного автора.")
            else:
                payload = {
                    "title": title,
                    "subtitle": str(st.session_state.get("add_book_subtitle", "")).strip() or None,
                    "isbn": str(st.session_state.get("add_book_isbn", "")).strip() or None,
                    "publication_year": int(st.session_state["add_book_publication_year"]),
                    "language_code": str(st.session_state.get("add_book_language_code", "ru")).strip()
                    or "ru",
                    "publisher_id": int(st.session_state["add_book_publisher_id"]),
                    "category_id": int(st.session_state["add_book_category_id"]),
                    "pages": st.session_state.get("add_book_pages"),
                    "description": str(st.session_state.get("add_book_description", "")).strip() or None,
                    "author_ids": author_ids,
                }
                try:
                    created = post("/api/v1/books", payload, token=token)
                except ApiError as exc:
                    show_api_error(exc)
                else:
                    clear_keys(ADD_BOOK_KEYS)
                    set_flash("success", f"Книга добавлена (ID {created['book_id']})")
                    st.rerun()


def render_books_search_and_edit(
    token: str,
    publisher_names: dict[int, str],
    category_names: dict[int, str],
    author_names: dict[int, str],
) -> None:
    st.divider()
    st.subheader("Поиск, редактирование и удаление книг")

    search = st.text_input(
        "Поиск по каталогу (название, подзаголовок, ISBN)",
        key="fund_books_q",
    ).strip()
    if st.session_state.get("fund_books_q_applied") != search:
        st.session_state["fund_books_q_applied"] = search
        st.session_state["fund_books_page"] = 1

    page = int(st.session_state.get("fund_books_page", 1))
    try:
        envelope = get(
            "/api/v1/books",
            token=token,
            params={
                "q": search or None,
                "page": page,
                "page_size": 10,
                "sort": "book_id",
                "order": "asc",
            },
        )
    except ApiError as exc:
        show_api_error(exc)
        return

    items = envelope.get("items", [])
    pages = int(envelope.get("pages", 0))
    if pages and page > pages:
        st.session_state["fund_books_page"] = pages
        st.rerun()
    if not items:
        st.info("Книги не найдены.")
        return

    render_pager("fund_books_page", envelope)

    items_by_id = {item["book_id"]: item for item in items}
    ids = list(items_by_id)
    selected_key = "fund_books_selected"
    if st.session_state.get(selected_key) not in ids:
        st.session_state[selected_key] = ids[0]
    selected_id = st.selectbox(
        "Выберите книгу",
        options=ids,
        format_func=lambda book_id: (
            f"#{book_id} — {items_by_id[book_id]['title']} ({items_by_id[book_id]['publication_year']})"
        ),
        key=selected_key,
    )
    book = items_by_id[selected_id]

    edit_keys = {field: f"edit_book_{selected_id}_{field}" for field in EDIT_BOOK_FIELDS}
    defaults: dict[str, Any] = {
        "title": book["title"],
        "subtitle": book.get("subtitle") or "",
        "isbn": book.get("isbn") or "",
        "publication_year": int(book["publication_year"]),
        "language_code": book["language_code"],
        "publisher_id": book["publisher"]["publisher_id"],
        "category_id": book["category"]["category_id"],
        "pages": book.get("pages"),
        "description": book.get("description") or "",
        "author_ids": [author["author_id"] for author in book.get("authors", [])],
    }
    for field, value in defaults.items():
        st.session_state.setdefault(edit_keys[field], value)

    if st.session_state.get(edit_keys["publisher_id"]) not in publisher_names:
        st.session_state[edit_keys["publisher_id"]] = next(iter(publisher_names))
    if st.session_state.get(edit_keys["category_id"]) not in category_names:
        st.session_state[edit_keys["category_id"]] = next(iter(category_names))
    st.session_state[edit_keys["author_ids"]] = [
        author_id
        for author_id in st.session_state.get(edit_keys["author_ids"], [])
        if author_id in author_names
    ]

    with st.form(f"edit_book_form_{selected_id}"):
        row1 = st.columns([2, 2])
        with row1[0]:
            st.text_input("Название *", key=edit_keys["title"], max_chars=300)
        with row1[1]:
            st.text_input("Подзаголовок", key=edit_keys["subtitle"], max_chars=300)

        row2 = st.columns([2, 1, 1, 1])
        with row2[0]:
            st.text_input("ISBN", key=edit_keys["isbn"], max_chars=20)
        with row2[1]:
            st.number_input(
                "Год издания *",
                min_value=1400,
                max_value=2100,
                step=1,
                key=edit_keys["publication_year"],
            )
        with row2[2]:
            st.text_input("Язык (код)", key=edit_keys["language_code"], max_chars=3)
        with row2[3]:
            st.number_input(
                "Страниц",
                min_value=1,
                max_value=20000,
                step=1,
                placeholder="не указано",
                key=edit_keys["pages"],
            )

        row3 = st.columns(2)
        with row3[0]:
            st.selectbox(
                "Издательство *",
                options=list(publisher_names),
                format_func=lambda value: publisher_names[value],
                key=edit_keys["publisher_id"],
            )
        with row3[1]:
            st.selectbox(
                "Категория *",
                options=list(category_names),
                format_func=lambda value: category_names[value],
                key=edit_keys["category_id"],
            )

        st.multiselect(
            "Авторы * (порядок выбора сохраняется как порядок авторов)",
            options=list(author_names),
            format_func=lambda value: author_names[value],
            key=edit_keys["author_ids"],
        )
        st.text_area("Описание", key=edit_keys["description"], height=80)

        saved = st.form_submit_button("Сохранить изменения", type="primary")

    if saved:
        title = str(st.session_state.get(edit_keys["title"], "")).strip()
        author_ids = list(st.session_state.get(edit_keys["author_ids"], []))
        if not title:
            st.warning("Укажите название книги.")
        elif not author_ids:
            st.warning("Выберите хотя бы одного автора.")
        else:
            payload = {
                "title": title,
                "subtitle": str(st.session_state.get(edit_keys["subtitle"], "")).strip() or None,
                "isbn": str(st.session_state.get(edit_keys["isbn"], "")).strip() or None,
                "publication_year": int(st.session_state[edit_keys["publication_year"]]),
                "language_code": str(st.session_state.get(edit_keys["language_code"], "ru")).strip()
                or "ru",
                "publisher_id": int(st.session_state[edit_keys["publisher_id"]]),
                "category_id": int(st.session_state[edit_keys["category_id"]]),
                "pages": st.session_state.get(edit_keys["pages"]),
                "description": str(st.session_state.get(edit_keys["description"], "")).strip() or None,
                "author_ids": author_ids,
            }
            try:
                patch(f"/api/v1/books/{selected_id}", payload, token=token)
            except ApiError as exc:
                show_api_error(exc)
            else:
                clear_keys(list(edit_keys.values()))
                set_flash("success", f"Изменения книги #{selected_id} сохранены")
                st.rerun()

    confirm_key = f"delete_book_confirm_{selected_id}"
    confirmed = st.checkbox(
        "Подтверждаю удаление книги (возможно только без экземпляров и истории)",
        key=confirm_key,
    )
    if st.button("Удалить книгу", key=f"delete_book_{selected_id}", disabled=not confirmed):
        try:
            delete(f"/api/v1/books/{selected_id}", token=token)
        except ApiError as exc:
            st.session_state.pop(confirm_key, None)
            handle_api_error_flash(exc)
        else:
            clear_keys([*edit_keys.values(), confirm_key, selected_key])
            set_flash("success", f"Книга #{selected_id} удалена")
            st.rerun()


def books_tab() -> None:
    token = require_auth()[0]
    references = load_reference_lists(token)
    if references is None:
        return
    publisher_names, category_names, author_names = references
    render_add_book_form(token, publisher_names, category_names, author_names)
    render_books_search_and_edit(token, publisher_names, category_names, author_names)


# ---------------------------------------------------------------------------
# Экземпляры
# ---------------------------------------------------------------------------


def render_add_copy_form(token: str) -> None:
    st.subheader("Добавить экземпляр книги")
    search = st.text_input(
        "Найдите книгу, для которой добавляется экземпляр",
        key="fund_copy_add_search",
        placeholder="Название или ISBN",
    ).strip()

    try:
        envelope = get(
            "/api/v1/books",
            token=token,
            params={
                "q": search or None,
                "page": 1,
                "page_size": 20,
                "sort": "book_id",
                "order": "asc",
            },
        )
    except ApiError as exc:
        show_api_error(exc)
        return

    books = envelope.get("items", [])
    if not books:
        st.info("Книги не найдены. Измените поисковый запрос.")
        return

    books_by_id = {item["book_id"]: item for item in books}
    ids = list(books_by_id)
    if st.session_state.get("fund_copy_add_book_id") not in ids:
        st.session_state["fund_copy_add_book_id"] = ids[0]
    selected_book_id = st.selectbox(
        "Книга",
        options=ids,
        format_func=lambda book_id: (
            f"#{book_id} — {books_by_id[book_id]['title']} "
            f"({books_by_id[book_id]['publication_year']}), "
            f"в наличии: {books_by_id[book_id]['copies_available']}/"
            f"{books_by_id[book_id]['copies_total']}"
        ),
        key="fund_copy_add_book_id",
    )

    st.session_state.setdefault("add_copy_condition", "good")
    st.session_state.setdefault("add_copy_acquired_at", date.today())
    st.session_state.setdefault("add_copy_replacement_price", 0.0)

    with st.form("add_copy_form", clear_on_submit=False):
        row1 = st.columns(2)
        with row1[0]:
            st.text_input("Инвентарный номер *", key="add_copy_inventory_number", max_chars=30)
        with row1[1]:
            st.text_input("Штрихкод *", key="add_copy_barcode", max_chars=50)
        row2 = st.columns(2)
        with row2[0]:
            st.text_input("Место хранения", key="add_copy_shelf_location", max_chars=100)
        with row2[1]:
            st.selectbox(
                "Состояние",
                options=CONDITION_ORDER,
                format_func=lambda value: CONDITION_LABELS.get(value, value),
                key="add_copy_condition",
            )
        row3 = st.columns(2)
        with row3[0]:
            st.date_input("Дата поступления", key="add_copy_acquired_at")
        with row3[1]:
            st.number_input(
                "Залоговая стоимость, руб.",
                min_value=0.0,
                max_value=99999999.99,
                step=10.0,
                format="%.2f",
                key="add_copy_replacement_price",
            )
        submitted = st.form_submit_button("Добавить экземпляр", type="primary")

    if submitted:
        inventory_number = str(st.session_state.get("add_copy_inventory_number", "")).strip()
        barcode = str(st.session_state.get("add_copy_barcode", "")).strip()
        if not inventory_number or not barcode:
            st.warning("Заполните инвентарный номер и штрихкод.")
        else:
            payload = {
                "inventory_number": inventory_number,
                "barcode": barcode,
                "shelf_location": str(st.session_state.get("add_copy_shelf_location", "")).strip() or None,
                "copy_condition": st.session_state["add_copy_condition"],
                "acquired_at": st.session_state["add_copy_acquired_at"].isoformat(),
                "replacement_price": f"{float(st.session_state['add_copy_replacement_price']):.2f}",
            }
            try:
                created = post(f"/api/v1/books/{selected_book_id}/copies", payload, token=token)
            except ApiError as exc:
                show_api_error(exc)
            else:
                clear_keys(ADD_COPY_KEYS)
                set_flash("success", f"Экземпляр добавлен (ID {created['copy_id']})")
                st.rerun()


def render_copies_search_and_edit(token: str) -> None:
    st.divider()
    st.subheader("Экземпляры фонда")

    row = st.columns([2, 1, 1])
    with row[0]:
        q = st.text_input(
            "Поиск (инв. номер, штрихкод, место хранения, название книги)",
            key="fund_copies_q",
        ).strip()
    with row[1]:
        status_choice = st.selectbox(
            "Статус",
            options=STATUS_ORDER,
            format_func=lambda value: "Все статусы" if value == "all" else STATUS_LABELS.get(value, value),
            key="fund_copies_status",
        )
    with row[2]:
        condition_choice = st.selectbox(
            "Состояние",
            options=CONDITION_FILTER_ORDER,
            format_func=lambda value: (
                "Все состояния" if value == "all" else CONDITION_LABELS.get(value, value)
            ),
            key="fund_copies_condition",
        )

    signature = (q, status_choice, condition_choice)
    if st.session_state.get("fund_copies_filters_applied") != signature:
        st.session_state["fund_copies_filters_applied"] = signature
        st.session_state["fund_copies_page"] = 1

    page = int(st.session_state.get("fund_copies_page", 1))
    try:
        envelope = get(
            "/api/v1/copies",
            token=token,
            params={
                "q": q or None,
                "status": None if status_choice == "all" else status_choice,
                "copy_condition": None if condition_choice == "all" else condition_choice,
                "page": page,
                "page_size": 10,
                "sort": "copy_id",
                "order": "asc",
            },
        )
    except ApiError as exc:
        show_api_error(exc)
        return

    items = envelope.get("items", [])
    pages = int(envelope.get("pages", 0))
    if pages and page > pages:
        st.session_state["fund_copies_page"] = pages
        st.rerun()
    if not items:
        st.info("Экземпляры не найдены.")
        return

    rows = [
        {
            "ID": item["copy_id"],
            "Книга": f"#{item['book_id']} — {item['book_title']}",
            "Инв. номер": item["inventory_number"],
            "Штрихкод": item["barcode"],
            "Место хранения": item.get("shelf_location") or "",
            "Состояние": CONDITION_LABELS.get(item["copy_condition"], item["copy_condition"]),
            "Статус": STATUS_LABELS.get(item["status"], item["status"]),
            "Поступил": item["acquired_at"],
            "Стоимость": item["replacement_price"],
        }
        for item in items
    ]
    st.dataframe(rows, hide_index=True)
    render_pager("fund_copies_page", envelope)

    items_by_id = {item["copy_id"]: item for item in items}
    ids = list(items_by_id)
    selected_key = "fund_copies_selected"
    if st.session_state.get(selected_key) not in ids:
        st.session_state[selected_key] = ids[0]
    selected_id = st.selectbox(
        "Выберите экземпляр",
        options=ids,
        format_func=lambda copy_id: (
            f"#{copy_id} — {items_by_id[copy_id]['inventory_number']} / "
            f"{items_by_id[copy_id]['book_title']} "
            f"({STATUS_LABELS.get(items_by_id[copy_id]['status'], items_by_id[copy_id]['status'])})"
        ),
        key=selected_key,
    )
    copy = items_by_id[selected_id]

    st.caption(
        f"Статус экземпляра: **{STATUS_LABELS.get(copy['status'], copy['status'])}** "
        "(изменяется автоматически при выдаче, возврате и бронировании)."
    )

    edit_prefix = f"edit_copy_{selected_id}_"
    edit_keys = {field: edit_prefix + field for field in EDIT_COPY_FIELDS}
    copy_defaults: dict[str, Any] = {
        "inventory_number": copy["inventory_number"],
        "barcode": copy["barcode"],
        "shelf_location": copy.get("shelf_location") or "",
        "copy_condition": copy["copy_condition"],
        "acquired_at": date.fromisoformat(copy["acquired_at"]),
        "replacement_price": float(copy["replacement_price"]),
    }
    for field, value in copy_defaults.items():
        st.session_state.setdefault(edit_keys[field], value)

    with st.form(f"edit_copy_form_{selected_id}"):
        row1 = st.columns(2)
        with row1[0]:
            st.text_input("Инвентарный номер *", key=edit_keys["inventory_number"], max_chars=30)
        with row1[1]:
            st.text_input("Штрихкод *", key=edit_keys["barcode"], max_chars=50)
        row2 = st.columns(2)
        with row2[0]:
            st.text_input("Место хранения", key=edit_keys["shelf_location"], max_chars=100)
        with row2[1]:
            st.selectbox(
                "Состояние",
                options=CONDITION_ORDER,
                format_func=lambda value: CONDITION_LABELS.get(value, value),
                key=edit_keys["copy_condition"],
            )
        row3 = st.columns(2)
        with row3[0]:
            st.date_input("Дата поступления", key=edit_keys["acquired_at"])
        with row3[1]:
            st.number_input(
                "Залоговая стоимость, руб.",
                min_value=0.0,
                max_value=99999999.99,
                step=10.0,
                format="%.2f",
                key=edit_keys["replacement_price"],
            )
        saved = st.form_submit_button("Сохранить изменения", type="primary")

    if saved:
        inventory_number = str(st.session_state.get(edit_keys["inventory_number"], "")).strip()
        barcode = str(st.session_state.get(edit_keys["barcode"], "")).strip()
        if not inventory_number or not barcode:
            st.warning("Заполните инвентарный номер и штрихкод.")
        else:
            payload = {
                "inventory_number": inventory_number,
                "barcode": barcode,
                "shelf_location": str(st.session_state.get(edit_keys["shelf_location"], "")).strip()
                or None,
                "copy_condition": st.session_state[edit_keys["copy_condition"]],
                "acquired_at": st.session_state[edit_keys["acquired_at"]].isoformat(),
                "replacement_price": f"{float(st.session_state[edit_keys['replacement_price']]):.2f}",
            }
            try:
                patch(f"/api/v1/copies/{selected_id}", payload, token=token)
            except ApiError as exc:
                show_api_error(exc)
            else:
                clear_keys(list(edit_keys.values()))
                set_flash("success", f"Изменения экземпляра #{selected_id} сохранены")
                st.rerun()

    if copy["status"] != "available":
        st.info(
            "Удалить можно только доступный экземпляр. "
            "Для выданных, зарезервированных, утраченных или списанных экземпляров удаление недоступно."
        )
        return

    confirm_key = f"delete_copy_confirm_{selected_id}"
    confirmed = st.checkbox("Подтверждаю удаление экземпляра", key=confirm_key)
    if st.button("Удалить экземпляр", key=f"delete_copy_{selected_id}", disabled=not confirmed):
        try:
            delete(f"/api/v1/copies/{selected_id}", token=token)
        except ApiError as exc:
            st.session_state.pop(confirm_key, None)
            handle_api_error_flash(exc)
        else:
            clear_keys([*edit_keys.values(), confirm_key, selected_key])
            set_flash("success", f"Экземпляр #{selected_id} удалён")
            st.rerun()


def copies_tab() -> None:
    token = require_auth()[0]
    render_add_copy_form(token)
    render_copies_search_and_edit(token)


# ---------------------------------------------------------------------------
# Точка входа страницы
# ---------------------------------------------------------------------------


def main() -> None:
    token, user = require_auth()
    if not is_staff(user):
        st.error(
            "Раздел доступен только сотрудникам библиотеки (роли «Библиотекарь» и «Администратор»)."
        )
        st.stop()

    st.title("🗂️ Управление фондом")
    st.caption("Добавление, изменение и удаление книг, экземпляров и справочников каталога.")
    show_flash()

    st.session_state.setdefault("fund_books_page", 1)
    st.session_state.setdefault("fund_copies_page", 1)

    books_section, copies_section, publishers_section, categories_section, authors_section = st.tabs(
        ["Книги", "Экземпляры", "Издательства", "Категории", "Авторы"]
    )
    with books_section:
        books_tab()
    with copies_section:
        copies_tab()
    with publishers_section:
        publishers_tab()
    with categories_section:
        categories_tab()
    with authors_section:
        authors_tab()


main()
