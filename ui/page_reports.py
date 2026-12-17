"""Отчёты и аналитика по представлениям и MV (librarian/admin)."""

from __future__ import annotations

import api_client as api
import streamlit as st
import ui_helpers
from api_client import ApiError

token, user = ui_helpers.require_auth()
if not ui_helpers.is_staff(user):
    st.error("Раздел доступен только сотрудникам библиотеки.")
    st.stop()

SECTIONS = [
    "Сводка",
    "Фонд по категориям",
    "Популярные книги",
    "Популярные авторы",
    "Просроченные выдачи",
    "Должники",
    "Помесячная динамика",
    "Эффективность броней",
]


def show_dataframe(rows: list[dict], empty_message: str = "Нет данных.") -> None:
    if not rows:
        st.info(empty_message)
    else:
        st.dataframe(rows, use_container_width=True)


st.title("📊 Отчёты и аналитика")
ui_helpers.show_flash()

top_left, top_right = st.columns([3, 1])
with top_right:
    if ui_helpers.is_admin(user):
        if st.button("Обновить MV", type="primary", use_container_width=True):
            try:
                result = api.post("/api/v1/reports/refresh", {}, token=token)
            except ApiError as exc:
                ui_helpers.show_api_error(exc)
            else:
                st.success(f"MV обновлены: {result['refreshed_at']}")
    else:
        st.caption("Обновление MV доступно администратору.")

with top_left:
    section = st.radio("Отчёт", SECTIONS, horizontal=True, key="reports_section")

if section == "Сводка":
    try:
        summary = api.get("/api/v1/reports/summary", token=token)
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        st.stop()
    row1 = st.columns(4)
    row1[0].metric("Книг в каталоге", summary["books_total"])
    row1[1].metric("Экземпляров", summary["copies_total"])
    row1[2].metric("Доступно", summary["copies_available"])
    row1[3].metric("Выдано", summary["copies_loaned"])
    row2 = st.columns(4)
    row2[0].metric("Активных выдач", summary["active_loans"])
    row2[1].metric("Просрочено", summary["overdue_loans"])
    row2[2].metric("Читателей активных", summary["readers_active"])
    row2[3].metric("Заблокировано", summary["readers_blocked"])
    row3 = st.columns(4)
    row3[0].metric("Списано", summary["copies_written_off"])
    row3[1].metric("Утрачено", summary["copies_lost"])
    row3[2].metric("Броней ожидает", summary["reservations_waiting"])
    row3[3].metric("Броней готово", summary["reservations_ready"])
    st.metric(
        "Неоплаченные штрафы, руб.",
        summary["unpaid_fines_total"],
        help=f"Количество неоплаченных штрафов: {summary['unpaid_fines_count']}",
    )

elif section == "Фонд по категориям":
    try:
        rows = api.get("/api/v1/reports/fund", token=token)
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        st.stop()
    show_dataframe(rows, "Категорий и книг пока нет.")
    if rows:
        st.bar_chart({row["category_name"]: row["copies_total"] for row in rows})

elif section == "Популярные книги":
    c1, c2, c3, c4 = st.columns(4)
    q = c1.text_input("Поиск по названию/автору", key="rb_q")
    category = c2.text_input("Категория (точно)", key="rb_category")
    sort = c3.selectbox(
        "Сортировка",
        ["total_loans", "loans_last_90_days", "title", "last_loan_at"],
        format_func={
            "total_loans": "Всего выдач",
            "loans_last_90_days": "Выдач за 90 дней",
            "title": "Название",
            "last_loan_at": "Последняя выдача",
        }.get,
        key="rb_sort",
    )
    order = c4.selectbox("Порядок", ["desc", "asc"], key="rb_order")
    page = st.number_input("Страница", min_value=1, value=1, key="rb_page")
    try:
        data = api.get(
            "/api/v1/reports/popular-books",
            token=token,
            params={
                "q": q.strip() or None,
                "category_name": category.strip() or None,
                "sort": sort,
                "order": order,
                "page": page,
                "page_size": 20,
            },
        )
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        st.stop()
    st.caption(f"Всего: {data['total']}, страниц: {data['pages']}")
    show_dataframe(data["items"], "Книг не найдено.")
    if data.get("items"):
        st.line_chart(
            {item["title"]: item["total_loans"] for item in data["items"]},
        )

elif section == "Популярные авторы":
    c1, c2 = st.columns(2)
    days = c1.number_input("Период, дней", min_value=1, max_value=3650, value=90, key="ra_days")
    limit = c2.number_input("Лимит", min_value=1, max_value=100, value=20, key="ra_limit")
    try:
        rows = api.get(
            "/api/v1/reports/popular-authors",
            token=token,
            params={"days": days, "limit": limit},
        )
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        st.stop()
    show_dataframe(rows, "Авторов пока нет.")

elif section == "Просроченные выдачи":
    c1, c2 = st.columns(2)
    min_days = c1.number_input("Минимум дней просрочки", min_value=1, value=1, key="ro_days")
    page = c2.number_input("Страница", min_value=1, value=1, key="ro_page")
    try:
        data = api.get(
            "/api/v1/reports/overdue",
            token=token,
            params={"min_days": min_days, "page": page, "page_size": 20},
        )
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        st.stop()
    st.caption(f"Всего: {data['total']}, страниц: {data['pages']}")
    show_dataframe(data["items"], "Просроченных выдач нет.")

elif section == "Должники":
    c1, c2 = st.columns(2)
    only_over = c1.checkbox("Только превысившие лимит", key="rd_over")
    page = c2.number_input("Страница", min_value=1, value=1, key="rd_page")
    try:
        data = api.get(
            "/api/v1/reports/debtors",
            token=token,
            params={"only_over_limit": only_over, "page": page, "page_size": 20},
        )
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        st.stop()
    st.caption(f"Всего: {data['total']}, страниц: {data['pages']}")
    show_dataframe(data["items"], "Должников нет.")

elif section == "Помесячная динамика":
    months = st.number_input("Месяцев", min_value=1, max_value=120, value=12, key="rm_months")
    try:
        rows = api.get("/api/v1/reports/monthly", token=token, params={"months": months})
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        st.stop()
    show_dataframe(rows, "Данных по месяцам нет.")
    if rows:
        st.line_chart(
            {
                "Выдано": {row["month"]: row["loans_issued"] for row in rows},
                "Возвращено": {row["month"]: row["loans_returned"] for row in rows},
                "Утрачено": {row["month"]: row["loans_lost"] for row in rows},
            }
        )

else:
    try:
        row = api.get("/api/v1/reports/reservations", token=token)
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        st.stop()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Всего броней", row["total"])
    c2.metric("Ожидают", row["waiting"])
    c3.metric("Готовы", row["ready"])
    c4.metric("Конверсия", row["conversion_rate"])
    c5, c6, c7 = st.columns(3)
    c5.metric("Выполнено", row["fulfilled"])
    c6.metric("Отменено", row["cancelled"])
    c7.metric("Просрочено", row["expired"])
    st.caption(
        f"Среднее ожидание до готовности: {row['avg_wait_hours_to_ready']} ч • "
        f"до выдачи: {row['avg_wait_hours_to_fulfill']} ч"
    )
