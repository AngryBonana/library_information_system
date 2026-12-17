"""Точка входа Streamlit: вход в систему и ролевая навигация."""

from __future__ import annotations

import api_client as api
import streamlit as st
import ui_helpers
from api_client import ApiError

st.set_page_config(
    page_title="Информационная система библиотеки",
    page_icon="📚",
    layout="wide",
)
ui_helpers.init_auth_state()


def render_login() -> None:
    st.title("📚 Информационная система библиотеки")
    st.caption("Вход по логину и паролю. Доступ к разделам зависит от роли пользователя.")

    _, center, _ = st.columns([1, 1.3, 1])
    with center:
        with st.form("login_form"):
            login_value = st.text_input("Логин (e-mail)", placeholder="librarian01@library.local")
            password = st.text_input("Пароль", type="password")
            submitted = st.form_submit_button("Войти", type="primary", use_container_width=True)

        if submitted:
            if not login_value.strip() or not password:
                st.warning("Введите логин и пароль.")
            else:
                try:
                    data = api.login(login_value.strip(), password)
                except ApiError as exc:
                    ui_helpers.show_api_error(exc)
                else:
                    st.session_state["auth_token"] = data["access_token"]
                    st.session_state["auth_user"] = data["user"]
                    st.rerun()

        with st.expander("Демонстрационные учётные записи"):
            st.markdown(
                "- администратор: `admin@library.local`\n"
                "- библиотекарь: `librarian01@library.local`\n"
                "- читатель: `reader00003@example.com`\n\n"
                "Пароль по умолчанию: `demo12345` (задаётся переменной `DEMO_PASSWORD` "
                "при генерации данных).\n\n"
                "Перед первым входом заполните БД демонстрационными данными: "
                "`python -m scripts.generate_data --profile demo --reset`."
            )


user = ui_helpers.current_user()
if not user or not ui_helpers.current_token():
    render_login()
    st.stop()

with st.sidebar:
    st.markdown(f"**{user['login']}**")
    st.caption(f"Роль: {ui_helpers.role_label(user['role'])}")
    if st.button("Выйти", use_container_width=True):
        st.session_state["auth_token"] = None
        st.session_state["auth_user"] = None
        st.rerun()
    with st.expander("Сменить пароль"), st.form("change_password_form"):
        current_password = st.text_input("Текущий пароль", type="password")
        new_password = st.text_input("Новый пароль", type="password")
        if st.form_submit_button("Сменить пароль", use_container_width=True):
            if not current_password or not new_password:
                st.warning("Введите текущий и новый пароль.")
            else:
                try:
                    api.post(
                        "/api/v1/auth/password",
                        {
                            "current_password": current_password,
                            "new_password": new_password,
                        },
                        token=ui_helpers.current_token(),
                    )
                except ApiError as exc:
                    ui_helpers.show_api_error(exc)
                else:
                    st.success("Пароль изменён.")

pages = [
    st.Page("page_catalog.py", title="Каталог книг", icon="📚", default=True),
]
if ui_helpers.is_reader(user):
    pages.append(st.Page("page_cabinet.py", title="Личный кабинет", icon="👤"))
if ui_helpers.is_staff(user):
    pages.append(st.Page("page_fund.py", title="Управление фондом", icon="🗂️"))
    pages.append(st.Page("page_service.py", title="Обслуживание", icon="🔄"))
    pages.append(st.Page("page_readers.py", title="Читатели", icon="👥"))
    pages.append(st.Page("page_reports.py", title="Отчёты и аналитика", icon="📊"))
if ui_helpers.is_admin(user):
    pages.append(st.Page("page_admin.py", title="Администрирование", icon="🛠️"))

navigation = st.navigation(pages, position="sidebar")
navigation.run()
