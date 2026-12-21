"""Обслуживание: выдача, возврат, просрочки, брони, штрафы (librarian/admin)."""

from __future__ import annotations

import streamlit as st

import api_client as api
import ui_helpers
from api_client import ApiError

token, user = ui_helpers.require_auth()
if not ui_helpers.is_staff(user):
    st.error("Раздел доступен только сотрудникам библиотеки.")
    st.stop()


def act(path: str, payload: dict, success: str) -> None:
    try:
        api.post(path, payload, token=token)
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
    else:
        ui_helpers.set_flash("success", success)
        st.rerun()


def fetch(path: str, **params) -> list[dict]:
    """Одна страница списка с переключателем номера страницы."""
    page = st.number_input("Страница", min_value=1, value=1, key=f"page_{path}_{params}")
    try:
        data = api.get(path, token=token, params={**params, "page": page, "page_size": 20})
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        return []
    st.caption(f"Всего: {data['total']}, страниц: {data['pages']}")
    return data["items"]


def pick(label: str, items: list[dict], key: str, fmt) -> int | None:
    by_id = {item[key]: item for item in items}
    if not by_id:
        st.info("Записей нет.")
        return None
    return st.selectbox(label, list(by_id), format_func=lambda i: fmt(by_id[i]))


st.title("🔄 Обслуживание")
ui_helpers.show_flash()
section = st.radio("Раздел", ["Выдача", "Выдачи и возврат", "Брони", "Штрафы"], horizontal=True)

if section == "Выдача":
    with st.form("issue"):
        barcode = st.text_input("Штрихкод экземпляра")
        ticket = st.text_input("Номер читательского билета")
        notes = st.text_input("Примечание")
        submitted = st.form_submit_button("Выдать", type="primary")
    if submitted:
        if not barcode.strip() or not ticket.strip():
            st.warning("Укажите штрихкод и номер билета.")
        else:
            act(
                "/api/v1/loans",
                {"barcode": barcode.strip(), "ticket_number": ticket.strip(), "notes": notes.strip() or None},
                "Книга выдана.",
            )

elif section == "Выдачи и возврат":
    only_overdue = st.checkbox("Только просроченные")
    loans = fetch("/api/v1/loans", status="active", overdue=True if only_overdue else None)
    st.dataframe(
        [
            {
                "ID": x["loan_id"],
                "Книга": x["book_title"],
                "Штрихкод": x["barcode"],
                "Читатель": x["reader_name"],
                "Срок": x["due_at"][:10],
                "Просрочена": x["is_overdue"],
                "Продлений": x["renewed_count"],
            }
            for x in loans
        ],
        use_container_width=True,
    )
    loan_id = pick("Выдача", loans, "loan_id", lambda x: f"{x['barcode']} — {x['reader_name']}")
    if loan_id:
        condition = st.selectbox(
            "Состояние при возврате",
            ["good", "worn", "damaged"],
            format_func=ui_helpers.CONDITION_LABELS.get,
        )
        comment = st.text_input("Комментарий")
        damage = 0.0
        if condition == "damaged":
            damage = st.number_input("Штраф за повреждение, руб.", min_value=0.0, step=50.0)
        c1, c2, c3 = st.columns(3)
        if c1.button("Принять возврат", type="primary"):
            act(
                f"/api/v1/loans/{loan_id}/return",
                {
                    "condition": condition,
                    "comment": comment.strip() or None,
                    "damage_fine": f"{damage:.2f}" if damage > 0 else None,
                },
                "Возврат принят.",
            )
        if c2.button("Продлить"):
            act(f"/api/v1/loans/{loan_id}/renew", {}, "Срок продлён.")
        if c3.button("Отметить утрату"):
            act(f"/api/v1/loans/{loan_id}/lost", {}, "Утрата оформлена.")

elif section == "Брони":
    with st.form("reserve"):
        reader_id = st.number_input("ID читателя", min_value=1, value=1)
        book_id = st.number_input("ID книги", min_value=1, value=1)
        if st.form_submit_button("Забронировать"):
            act("/api/v1/reservations", {"reader_id": reader_id, "book_id": book_id}, "Бронь создана.")
    if st.button("Закрыть просроченные брони"):
        act("/api/v1/reservations/expire", {}, "Просроченные брони закрыты.")
    status = st.selectbox("Статус", ["ready", "waiting", "fulfilled", "cancelled", "expired"])
    items = fetch("/api/v1/reservations", status=status)
    st.dataframe(items, use_container_width=True)
    if status in ("ready", "waiting"):
        res_id = pick(
            "Бронь", items, "reservation_id", lambda x: f"{x['book_title']} — {x['reader_name']}"
        )
        if res_id:
            c1, c2 = st.columns(2)
            if status == "ready" and c1.button("Выдать по брони", type="primary"):
                act(f"/api/v1/reservations/{res_id}/issue", {}, "Книга выдана.")
            if status == "waiting" and c1.button("Отметить готовой"):
                act(f"/api/v1/reservations/{res_id}/ready", {}, "Бронь готова к выдаче.")
            if c2.button("Отменить бронь"):
                act(f"/api/v1/reservations/{res_id}/cancel", {}, "Бронь отменена.")

else:
    status = st.selectbox("Статус", ["unpaid", "paid", "waived"])
    fines = fetch("/api/v1/fines", status=status)
    st.dataframe(fines, use_container_width=True)
    if status == "unpaid":
        fine_id = pick("Штраф", fines, "fine_id", lambda x: f"{x['reader_name']} — {x['amount']} руб.")
        if fine_id:
            c1, c2 = st.columns(2)
            if c1.button("Оплачен", type="primary"):
                act(f"/api/v1/fines/{fine_id}/pay", {}, "Оплата принята.")
            if c2.button("Списать"):
                act(f"/api/v1/fines/{fine_id}/waive", {}, "Штраф списан.")
