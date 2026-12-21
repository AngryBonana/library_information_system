"""Администрирование: сотрудники, учётные записи и журнал аудита (только admin)."""

from __future__ import annotations

import api_client as api
import streamlit as st
import ui_helpers
from api_client import ApiError

token, user = ui_helpers.require_auth()
if not ui_helpers.is_admin(user):
    st.error("Раздел доступен только администраторам.")
    st.stop()

ROLE_LABELS = {"reader": "Читатель", "librarian": "Библиотекарь", "admin": "Администратор"}
OPERATIONS = ["INSERT", "UPDATE", "DELETE"]


def act(call, success: str) -> None:
    try:
        call()
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
    else:
        ui_helpers.set_flash("success", success)
        st.rerun()


st.title("🛠️ Администрирование")
ui_helpers.show_flash()

section = st.radio(
    "Раздел", ["Сотрудники", "Учётные записи", "Журнал аудита"], horizontal=True, key="admin_section"
)

if section == "Сотрудники":
    with st.expander("Создать сотрудника"), st.form("create_employee"):
        c1, c2 = st.columns(2)
        personnel_number = c1.text_input("Табельный номер")
        position = c2.text_input("Должность")
        last_name = c1.text_input("Фамилия")
        first_name = c2.text_input("Имя")
        middle_name = c1.text_input("Отчество")
        email = c2.text_input("E-mail")
        hired_at = c1.text_input("Дата приёма (YYYY-MM-DD, пусто = сегодня)")
        if st.form_submit_button("Создать", type="primary"):
            payload = {
                "personnel_number": personnel_number,
                "last_name": last_name,
                "first_name": first_name,
                "middle_name": middle_name.strip() or None,
                "email": email,
                "position": position,
                "hired_at": hired_at.strip() or None,
            }
            act(
                lambda: api.post("/api/v1/admin/employees", payload, token=token),
                "Сотрудник создан.",
            )

    c1, c2, c3, c4 = st.columns(4)
    q = c1.text_input("Поиск", key="emp_q")
    dismissed_filter = c2.selectbox(
        "Статус",
        ["all", "active", "dismissed"],
        format_func={"all": "Все", "active": "Работающие", "dismissed": "Уволенные"}.get,
        key="emp_status",
    )
    page = c3.number_input("Страница", min_value=1, value=1, key="emp_page")
    dismissed_param = None if dismissed_filter == "all" else dismissed_filter == "dismissed"
    try:
        data = api.get(
            "/api/v1/admin/employees",
            token=token,
            params={
                "q": q.strip() or None,
                "dismissed": dismissed_param,
                "page": page,
                "page_size": 20,
            },
        )
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        st.stop()
    st.caption(f"Всего: {data['total']}, страниц: {data['pages']}")
    if not data["items"]:
        st.info("Сотрудники не найдены.")
    else:
        st.dataframe(data["items"], use_container_width=True)
        employees = {item["employee_id"]: item for item in data["items"]}
        employee_id = st.selectbox(
            "Сотрудник",
            list(employees),
            format_func=lambda i: (
                f"{employees[i]['personnel_number']} — {employees[i]['last_name']} "
                f"{employees[i]['first_name']}"
            ),
            key="emp_pick",
        )
        employee = employees[employee_id]
        with st.form(f"edit_employee_{employee_id}"):
            email = st.text_input("E-mail", employee["email"])
            position = st.text_input("Должность", employee["position"])
            dismissed_at = st.text_input(
                "Дата увольнения (YYYY-MM-DD, пусто = работает)",
                employee["dismissed_at"] or "",
            )
            if st.form_submit_button("Сохранить"):
                payload = {
                    "email": email,
                    "position": position,
                    "dismissed_at": dismissed_at.strip() or None,
                }
                act(
                    lambda: api.patch(f"/api/v1/admin/employees/{employee_id}", payload, token=token),
                    "Сотрудник обновлён.",
                )
        if st.button("Удалить сотрудника", key=f"del_emp_{employee_id}"):
            act(
                lambda: api.delete(f"/api/v1/admin/employees/{employee_id}", token=token),
                "Сотрудник удалён.",
            )

elif section == "Учётные записи":
    with st.expander("Создать учётную запись"), st.form("create_account"):
        login_value = st.text_input("Логин")
        password = st.text_input("Пароль", type="password")
        role = st.selectbox("Роль", list(ROLE_LABELS), format_func=ROLE_LABELS.get)
        reader_id = st.number_input("ID читателя (для reader)", min_value=0, value=0)
        employee_id = st.number_input("ID сотрудника (для librarian/admin)", min_value=0, value=0)
        is_active = st.checkbox("Активна", value=True)
        if st.form_submit_button("Создать", type="primary"):
            payload = {
                "login": login_value.strip(),
                "password": password,
                "role": role,
                "is_active": is_active,
                "reader_id": int(reader_id) if reader_id else None,
                "employee_id": int(employee_id) if employee_id else None,
            }
            act(
                lambda: api.post("/api/v1/admin/accounts", payload, token=token),
                "Учётная запись создана.",
            )

    c1, c2, c3, c4 = st.columns(4)
    q = c1.text_input("Поиск по логину", key="acc_q")
    role_filter = c2.selectbox(
        "Роль",
        ["all", "reader", "librarian", "admin"],
        format_func=lambda v: "Все" if v == "all" else ROLE_LABELS.get(v, v),
        key="acc_role",
    )
    active_filter = c3.selectbox(
        "Активность",
        ["all", "active", "disabled"],
        format_func={"all": "Все", "active": "Активные", "disabled": "Отключённые"}.get,
        key="acc_active",
    )
    page = c4.number_input("Страница", min_value=1, value=1, key="acc_page")
    params = {
        "q": q.strip() or None,
        "role": None if role_filter == "all" else role_filter,
        "is_active": None if active_filter == "all" else active_filter == "active",
        "page": page,
        "page_size": 20,
    }
    try:
        data = api.get("/api/v1/admin/accounts", token=token, params=params)
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        st.stop()
    st.caption(f"Всего: {data['total']}, страниц: {data['pages']}")
    if not data["items"]:
        st.info("Учётные записи не найдены.")
    else:
        st.dataframe(data["items"], use_container_width=True)
        accounts = {item["user_id"]: item for item in data["items"]}
        user_id = st.selectbox(
            "Учётная запись",
            list(accounts),
            format_func=lambda i: f"{accounts[i]['login']} ({accounts[i]['role']})",
            key="acc_pick",
        )
        account = accounts[user_id]
        new_active = st.checkbox("Активна", account["is_active"], key=f"acc_active_{user_id}")
        if st.button("Сохранить активность", key=f"acc_save_{user_id}"):
            act(
                lambda: api.patch(
                    f"/api/v1/admin/accounts/{user_id}",
                    {"is_active": new_active},
                    token=token,
                ),
                "Учётная запись обновлена.",
            )
        with st.form(f"reset_password_{user_id}"):
            new_password = st.text_input("Новый пароль", type="password")
            if st.form_submit_button("Сбросить пароль"):
                act(
                    lambda: api.post(
                        f"/api/v1/admin/accounts/{user_id}/reset-password",
                        {"new_password": new_password},
                        token=token,
                    ),
                    "Пароль сброшен.",
                )

else:
    c1, c2, c3, c4 = st.columns(4)
    entity_name = c1.text_input("Сущность (entity_name)", key="audit_entity")
    operation = c2.selectbox("Операция", ["all", *OPERATIONS], key="audit_operation")
    entity_id = c3.number_input("ID сущности (0 = любое)", min_value=0, value=0, key="audit_entity_id")
    page = c4.number_input("Страница", min_value=1, value=1, key="audit_page")
    c5, c6, c7 = st.columns(3)
    changed_from = c5.text_input("С даты (YYYY-MM-DD)", key="audit_from")
    changed_to = c6.text_input("По дату (YYYY-MM-DD)", key="audit_to")
    app_user_id = c7.number_input("ID пользователя (0 = любой)", min_value=0, value=0, key="audit_user")

    params = {
        "entity_name": entity_name.strip() or None,
        "operation": None if operation == "all" else operation,
        "entity_id": int(entity_id) if entity_id else None,
        "changed_from": f"{changed_from.strip()}T00:00:00Z" if changed_from.strip() else None,
        "changed_to": f"{changed_to.strip()}T23:59:59Z" if changed_to.strip() else None,
        "app_user_id": int(app_user_id) if app_user_id else None,
        "page": page,
        "page_size": 20,
    }
    try:
        data = api.get("/api/v1/admin/audit", token=token, params=params)
    except ApiError as exc:
        ui_helpers.show_api_error(exc)
        st.stop()
    st.caption(f"Всего: {data['total']}, страниц: {data['pages']}")
    if not data["items"]:
        st.info("Записей аудита не найдено.")
    else:
        st.dataframe(
            [
                {
                    "ID": item["audit_id"],
                    "Сущность": item["entity_name"],
                    "ID сущности": item["entity_id"],
                    "Операция": item["operation"],
                    "Время": item["changed_at"][:19],
                    "Пользователь": item["app_user_id"],
                    "DB-роль": item["db_user"],
                }
                for item in data["items"]
            ],
            use_container_width=True,
        )
        details = {item["audit_id"]: item for item in data["items"]}
        audit_id = st.selectbox("Запись аудита", list(details), key="audit_pick")
        with st.expander("Детали записи"):
            st.json(details[audit_id])
