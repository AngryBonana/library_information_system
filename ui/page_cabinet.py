"""Читательский кабинет: профиль, выдачи, брони и штрафы (только reader)."""

from __future__ import annotations

import api_client as api
import streamlit as st
import ui_helpers
from api_client import ApiError

token, user = ui_helpers.require_auth()
if not ui_helpers.is_reader(user):
    st.error("Раздел доступен только читателям библиотеки.")
    st.stop()

LOAN_STATUS = {
    "active": "Активные",
    "returned": "Возвращённые",
    "lost": "Утраченные",
}
RESERVATION_STATUS = {
    "waiting": "Ожидает",
    "ready": "Готова к выдаче",
    "fulfilled": "Выполнена",
    "cancelled": "Отменена",
    "expired": "Просрочена",
}
FINE_STATUS = {"unpaid": "Не оплачен", "paid": "Оплачен", "waived": "Списан"}


def act(path: str, payload: dict, success: str) -> None:
    try:
        api.post(path, payload, token=token)
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
    else:
        ui_helpers.set_flash("success", success)
        st.rerun()


def page_params(prefix: str) -> dict:
    page = st.number_input("Страница", min_value=1, value=1, key=f"{prefix}_page")
    return {"page": page, "page_size": 20}


def load_list(path: str, prefix: str, **params):
    try:
        return api.get(path, token=token, params={**params, **page_params(prefix)})
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        return None


st.title("👤 Личный кабинет читателя")
ui_helpers.show_flash()

try:
    profile = api.get("/api/v1/cabinet/profile", token=token)
except ApiError as exc:
    ui_helpers.show_api_error(exc)
    st.stop()

c1, c2, c3, c4 = st.columns(4)
c1.metric("Книг на руках", profile["active_loans"])
c2.metric("Просрочено", profile["overdue_loans"])
c3.metric("Неоплаченные штрафы, руб.", profile["unpaid_fines_total"])
c4.metric("Статус", profile["status"])
st.markdown(
    f"**{profile['last_name']} {profile['first_name']} "
    f"{profile.get('middle_name') or ''}**  \n"
    f"Билет: `{profile['ticket_number']}` • Категория: {profile['category_name']} "
    f"(лимит {profile['max_active_loans']} книг, срок {profile['loan_days']} дн., "
    f"ставка {profile['daily_fine']} руб./день)  \n"
    f"E-mail: {profile['email']} • Телефон: {profile.get('phone') or '—'}"
)
if profile.get("block_reason"):
    st.warning(f"Причина блокировки: {profile['block_reason']}")

section = st.radio(
    "Раздел", ["Мои выдачи", "Мои брони", "Мои штрафы"], horizontal=True, key="cabinet_section"
)

if section == "Мои выдачи":
    status = st.selectbox(
        "Статус",
        ["active", "returned", "lost"],
        format_func=LOAN_STATUS.get,
        key="cabinet_loan_status",
    )
    data = load_list("/api/v1/cabinet/loans", "cabinet_loans", status=status)
    if data is not None:
        st.caption(f"Всего: {data['total']}, страниц: {data['pages']}")
        st.dataframe(
            [
                {
                    "ID": item["loan_id"],
                    "Книга": item["book_title"],
                    "Штрихкод": item["barcode"],
                    "Выдана": item["issued_at"][:10],
                    "Срок": item["due_at"][:10],
                    "Просрочена": item["is_overdue"],
                    "Продлений": item["renewed_count"],
                    "Штрафы, руб.": item["fines_total"],
                    "Возвращена": (item.get("returned_at") or "")[:10],
                }
                for item in data["items"]
            ],
            use_container_width=True,
        )

elif section == "Мои брони":
    with st.form("cabinet_reserve"):
        book_id = st.number_input("ID книги для бронирования", min_value=1, value=1)
        st.caption("Бронь доступна, если книга ещё не выдана вам и не забронирована вами ранее.")
        submitted = st.form_submit_button("Забронировать", type="primary")
    if submitted:
        act("/api/v1/cabinet/reservations", {"book_id": int(book_id)}, "Книга забронирована.")

    data = load_list("/api/v1/cabinet/reservations", "cabinet_reservations")
    if data is not None:
        st.caption(f"Всего: {data['total']}, страниц: {data['pages']}")
        if data["items"]:
            st.dataframe(
                [
                    {
                        "ID": item["reservation_id"],
                        "Книга": item["book_title"],
                        "Статус": RESERVATION_STATUS.get(item["status"], item["status"]),
                        "Создана": item["created_at"][:16],
                        "Готова": (item.get("ready_at") or "")[:16],
                        "Закрыта": (item.get("closed_at") or "")[:16],
                    }
                    for item in data["items"]
                ],
                use_container_width=True,
            )
            active = [item for item in data["items"] if item["status"] in ("waiting", "ready")]
            if active:
                by_id = {item["reservation_id"]: item for item in active}
                reservation_id = st.selectbox(
                    "Активная бронь",
                    list(by_id),
                    format_func=lambda i: f"№{i} — {by_id[i]['book_title']}",
                    key="cabinet_reservation_pick",
                )
                if st.button("Отменить выбранную бронь"):
                    act(
                        f"/api/v1/cabinet/reservations/{reservation_id}/cancel",
                        {},
                        "Бронь отменена.",
                    )
        else:
            st.info("Броней пока нет.")

else:
    status = st.selectbox(
        "Статус",
        ["unpaid", "paid", "waived"],
        format_func=FINE_STATUS.get,
        key="cabinet_fine_status",
    )
    data = load_list("/api/v1/cabinet/fines", "cabinet_fines", status=status)
    if data is not None:
        st.caption(f"Всего: {data['total']}, страниц: {data['pages']}")
        st.dataframe(
            [
                {
                    "ID": item["fine_id"],
                    "Тип": item["fine_type"],
                    "Сумма, руб.": item["amount"],
                    "Причина": item["reason"],
                    "Статус": FINE_STATUS.get(item["status"], item["status"]),
                    "Начислен": item["assessed_at"][:16],
                    "Закрыт": (item.get("closed_at") or "")[:16],
                }
                for item in data["items"]
            ],
            use_container_width=True,
        )
