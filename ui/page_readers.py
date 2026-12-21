"""Читатели: поиск, карточка, регистрация, блокировка, архив, выдача (librarian/admin)."""

from __future__ import annotations

import streamlit as st

import api_client as api
import ui_helpers
from api_client import ApiError

token, user = ui_helpers.require_auth()
if not ui_helpers.is_staff(user):
    st.error("Раздел доступен только сотрудникам библиотеки.")
    st.stop()


def act(call, success: str) -> None:
    try:
        call()
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
    else:
        ui_helpers.set_flash("success", success)
        st.rerun()


st.title("👥 Читатели")
ui_helpers.show_flash()

try:
    categories = api.get("/api/v1/reader-categories", token=token)
except ApiError as exc:
    ui_helpers.show_api_error(exc)
    st.stop()
category_names = {c["reader_category_id"]: c["name"] for c in categories}

with st.expander("Зарегистрировать читателя"):
    with st.form("new_reader"):
        ticket = st.text_input("Номер билета")
        last = st.text_input("Фамилия")
        first = st.text_input("Имя")
        middle = st.text_input("Отчество")
        email = st.text_input("E-mail")
        phone = st.text_input("Телефон")
        category = st.selectbox("Категория", list(category_names), format_func=category_names.get)
        if st.form_submit_button("Создать", type="primary"):
            payload = {
                "ticket_number": ticket,
                "last_name": last,
                "first_name": first,
                "middle_name": middle.strip() or None,
                "email": email,
                "phone": phone.strip() or None,
                "reader_category_id": category,
            }
            act(lambda: api.post("/api/v1/readers", payload, token=token), "Читатель зарегистрирован.")

q = st.text_input("Поиск по ФИО, билету или e-mail")
page = st.number_input("Страница", min_value=1, value=1)
try:
    data = api.get("/api/v1/readers", token=token, params={"q": q, "page": page, "page_size": 20})
except ApiError as exc:
    ui_helpers.show_api_error(exc)
    st.stop()
st.caption(f"Всего: {data['total']}, страниц: {data['pages']}")
readers = {r["reader_id"]: r for r in data["items"]}
if not readers:
    st.info("Читатели не найдены.")
    st.stop()

reader_id = st.selectbox(
    "Читатель",
    list(readers),
    format_func=lambda i: (
        f"{readers[i]['ticket_number']} — {readers[i]['last_name']} {readers[i]['first_name']}"
    ),
)
try:
    card = api.get(f"/api/v1/readers/{reader_id}", token=token)
except ApiError as exc:
    ui_helpers.show_api_error(exc)
    st.stop()

c1, c2, c3 = st.columns(3)
c1.metric("Статус", card["status"])
c2.metric("Книг на руках", card["active_loans"])
c3.metric("Долг, руб.", card["unpaid_fines"])
if card["block_reason"]:
    st.warning(f"Причина блокировки: {card['block_reason']}")

path = f"/api/v1/readers/{reader_id}"
with st.form(f"edit_{reader_id}"):
    email = st.text_input("E-mail", card["email"])
    phone = st.text_input("Телефон", card["phone"] or "")
    ids = list(category_names)
    category = st.selectbox(
        "Категория", ids, index=ids.index(card["reader_category_id"]), format_func=category_names.get
    )
    blocked = st.checkbox("Заблокирован", card["status"] == "blocked")
    reason = st.text_input("Причина блокировки", card["block_reason"] or "")
    if st.form_submit_button("Сохранить"):
        payload = {
            "email": email,
            "phone": phone.strip() or None,
            "reader_category_id": category,
            "status": "blocked" if blocked else "active",
            "block_reason": reason.strip() or None,
        }
        if card["status"] == "archived" and not blocked:
            del payload["status"]  # обычное сохранение не выводит из архива
        act(lambda: api.patch(path, payload, token=token), "Изменения сохранены.")

barcode = st.text_input("Штрихкод для выдачи этому читателю")
if st.button("Выдать книгу") and barcode.strip():
    act(
        lambda: api.post(
            "/api/v1/loans", {"reader_id": reader_id, "barcode": barcode.strip()}, token=token
        ),
        "Книга выдана.",
    )
if card["status"] != "archived" and st.button("Архивировать читателя"):
    act(lambda: api.delete(path, token=token), "Читатель архивирован.")
