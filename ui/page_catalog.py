"""Страница «Каталог книг»: поиск, фильтры, сортировка и пагинация.

Данные запрашиваются только через REST API (без прямого подключения к PostgreSQL).
Раздел доступен всем авторизованным пользователям, при этом GET-запросы каталога
в API являются публичными.
"""

from __future__ import annotations

from typing import Any

import streamlit as st

from api_client import ApiError, get, get_all_items
from ui_helpers import author_fio, current_token, show_api_error

SORT_OPTIONS = {
    "added_at": "Дате добавления",
    "title": "Названию",
    "publication_year": "Году издания",
    "book_id": "ID книги",
}
ORDER_OPTIONS = {"desc": "По убыванию", "asc": "По возрастанию"}
AVAILABILITY_OPTIONS = {
    "any": "Не важно",
    "true": "Есть свободные экземпляры",
    "false": "Нет свободных экземпляров",
}
PAGE_SIZE_OPTIONS = [12, 6, 24, 48]

FILTER_KEYS = (
    "cf_q",
    "cf_publisher_id",
    "cf_category_id",
    "cf_author_id",
    "cf_year_from",
    "cf_year_to",
    "cf_available",
    "cf_sort",
    "cf_order",
    "cf_page_size",
)


def init_state() -> None:
    # Значения виджетов (cf_*) создаются самими виджетами при первом запуске,
    # а здесь хранится только состояние пагинации и сигнатура применённых фильтров.
    st.session_state.setdefault("catalog_page", 1)
    st.session_state.setdefault("catalog_last_signature", None)


def ensure_option(select_key: str, valid_values: set[Any], fallback: Any) -> None:
    if select_key in st.session_state and st.session_state[select_key] not in valid_values:
        st.session_state[select_key] = fallback


def render_book_card(book: dict[str, Any]) -> None:
    with st.container(border=True):
        st.markdown(f"### {book['title']}")
        if book.get("subtitle"):
            st.caption(book["subtitle"])

        authors = ", ".join(author_fio(author) for author in book.get("authors", []))
        st.markdown(f"**Авторы:** {authors or '—'}")

        st.write(
            f"**Издательство:** {book['publisher']['name']}  \n"
            f"**Год:** {book['publication_year']}  \n"
            f"**Категория:** {book['category']['name']}"
        )

        meta = []
        if book.get("isbn"):
            meta.append(f"ISBN: {book['isbn']}")
        if book.get("pages"):
            meta.append(f"Страниц: {book['pages']}")
        meta.append(f"Язык: {book['language_code']}")
        st.caption(" • ".join(meta))

        available = int(book.get("copies_available", 0))
        total = int(book.get("copies_total", 0))
        if available > 0:
            st.success(f"Доступно: {available} из {total}")
        elif total > 0:
            st.warning(f"Нет свободных экземпляров (всего {total}, все выданы/зарезервированы)")
        else:
            st.info("В фонде пока нет экземпляров этой книги")

        if book.get("description"):
            with st.expander("Описание"):
                st.write(book["description"])


def main() -> None:
    token = current_token()
    init_state()

    st.title("📚 Каталог книг")
    st.caption("Поиск по библиографическому каталогу библиотеки.")

    try:
        publishers = get_all_items("/api/v1/publishers", token=token)
        categories = get_all_items("/api/v1/categories", token=token)
        authors = get_all_items("/api/v1/authors", token=token)
    except ApiError as exc:
        show_api_error(exc)
        st.stop()

    publisher_names = {item["publisher_id"]: item["name"] for item in publishers}
    category_names = {item["category_id"]: item["name"] for item in categories}
    author_names = {item["author_id"]: author_fio(item) for item in authors}

    ensure_option("cf_publisher_id", set(publisher_names), None)
    ensure_option("cf_category_id", set(category_names), None)
    ensure_option("cf_author_id", set(author_names), None)

    with st.container(border=True):
        st.markdown("**Фильтры и сортировка**")
        row1 = st.columns([2, 1, 1])
        with row1[0]:
            st.text_input(
                "Поиск (название, подзаголовок, ISBN)",
                key="cf_q",
                placeholder="Например, «маяк» или ISBN",
            )
        with row1[1]:
            st.selectbox(
                "Издательство",
                options=[None, *publisher_names],
                format_func=lambda value: "Все издательства" if value is None else publisher_names[value],
                key="cf_publisher_id",
            )
        with row1[2]:
            st.selectbox(
                "Категория",
                options=[None, *category_names],
                format_func=lambda value: "Все категории" if value is None else category_names[value],
                key="cf_category_id",
            )

        row2 = st.columns([1, 1, 1, 1, 1])
        with row2[0]:
            st.selectbox(
                "Автор",
                options=[None, *author_names],
                format_func=lambda value: "Все авторы" if value is None else author_names[value],
                key="cf_author_id",
            )
        with row2[1]:
            st.number_input(
                "Год от",
                min_value=1400,
                max_value=2100,
                step=1,
                value=None,
                placeholder="например, 1990",
                key="cf_year_from",
            )
        with row2[2]:
            st.number_input(
                "Год до",
                min_value=1400,
                max_value=2100,
                step=1,
                value=None,
                placeholder="например, 2025",
                key="cf_year_to",
            )
        with row2[3]:
            st.selectbox(
                "Наличие",
                options=list(AVAILABILITY_OPTIONS),
                format_func=lambda value: AVAILABILITY_OPTIONS[value],
                key="cf_available",
            )
        with row2[4]:
            st.selectbox(
                "Книг на странице",
                options=PAGE_SIZE_OPTIONS,
                key="cf_page_size",
            )

        row3 = st.columns([1, 1, 1])
        with row3[0]:
            st.selectbox(
                "Сортировать по",
                options=list(SORT_OPTIONS),
                format_func=lambda value: SORT_OPTIONS[value],
                key="cf_sort",
            )
        with row3[1]:
            st.selectbox(
                "Порядок сортировки",
                options=list(ORDER_OPTIONS),
                format_func=lambda value: ORDER_OPTIONS[value],
                key="cf_order",
            )
        with row3[2]:
            st.write("")
            st.write("")
            if st.button("Сбросить фильтры"):
                for key in FILTER_KEYS:
                    st.session_state.pop(key, None)
                st.session_state["catalog_page"] = 1
                st.session_state["catalog_last_signature"] = None
                st.rerun()

    q = str(st.session_state["cf_q"]).strip()
    available_choice = st.session_state["cf_available"]
    params: dict[str, Any] = {
        "q": q or None,
        "publisher_id": st.session_state["cf_publisher_id"],
        "category_id": st.session_state["cf_category_id"],
        "author_id": st.session_state["cf_author_id"],
        "year_from": st.session_state["cf_year_from"],
        "year_to": st.session_state["cf_year_to"],
        "available": None if available_choice == "any" else available_choice,
        "sort": st.session_state["cf_sort"],
        "order": st.session_state["cf_order"],
        "page_size": int(st.session_state["cf_page_size"]),
    }

    signature = tuple(params.values())
    if signature != st.session_state["catalog_last_signature"]:
        st.session_state["catalog_last_signature"] = signature
        st.session_state["catalog_page"] = 1

    page = int(st.session_state.get("catalog_page", 1))
    params["page"] = page

    try:
        envelope = get("/api/v1/books", token=token, params=params)
    except ApiError as exc:
        show_api_error(exc)
        st.stop()

    items = envelope.get("items", [])
    total = int(envelope.get("total", 0))
    pages = int(envelope.get("pages", 0))
    if pages > 0 and page > pages:
        st.session_state["catalog_page"] = pages
        st.rerun()

    if total == 0:
        st.info("Книги не найдены. Измените условия поиска или сбросьте фильтры.")
        return

    st.markdown(f"Найдено книг: **{total}**. Страница **{page}** из **{max(pages, 1)}**.")

    for start in range(0, len(items), 2):
        columns = st.columns(2)
        for column, book in zip(columns, items[start : start + 2], strict=False):
            with column:
                render_book_card(book)

    nav_left, nav_info, nav_right = st.columns([1, 2, 1])
    with nav_left:
        if st.button("◀ Назад", disabled=page <= 1, key="catalog_prev"):
            st.session_state["catalog_page"] = max(1, page - 1)
            st.rerun()
    with nav_info:
        st.markdown(
            f"<div style='text-align:center'>Страница {page} из {max(pages, 1)}</div>",
            unsafe_allow_html=True,
        )
    with nav_right:
        if st.button("Вперёд ▶", disabled=page >= pages, key="catalog_next"):
            st.session_state["catalog_page"] = min(pages, page + 1)
            st.rerun()


main()
