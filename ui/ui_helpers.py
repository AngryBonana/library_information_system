"""Общие помощники Streamlit-интерфейса."""

from __future__ import annotations

from typing import Any

import streamlit as st
from api_client import ApiError

ROLE_LABELS = {
    "reader": "Читатель",
    "librarian": "Библиотекарь",
    "admin": "Администратор",
}

STATUS_LABELS = {
    "available": "Доступен",
    "loaned": "Выдан",
    "reserved": "Зарезервирован",
    "written_off": "Списан",
    "lost": "Утрачен",
}

CONDITION_LABELS = {
    "new": "Новое",
    "good": "Хорошее",
    "worn": "Потрёпанное",
    "damaged": "Повреждённое",
}


def init_auth_state() -> None:
    st.session_state.setdefault("auth_token", None)
    st.session_state.setdefault("auth_user", None)


def current_token() -> str | None:
    return st.session_state.get("auth_token")


def current_user() -> dict[str, Any] | None:
    return st.session_state.get("auth_user")


def is_staff(user: dict[str, Any] | None) -> bool:
    return bool(user and user.get("role") in ("librarian", "admin"))


def is_admin(user: dict[str, Any] | None) -> bool:
    return bool(user and user.get("role") == "admin")


def is_reader(user: dict[str, Any] | None) -> bool:
    return bool(user and user.get("role") == "reader")


def role_label(role: str) -> str:
    return ROLE_LABELS.get(role, role)


def require_auth() -> tuple[str, dict[str, Any]]:
    token = current_token()
    user = current_user()
    if not token or not user:
        st.warning("Требуется вход в систему.")
        st.stop()
    return token, user


def set_flash(kind: str, message: str) -> None:
    st.session_state["flash"] = {"kind": kind, "message": message}


def show_flash() -> None:
    flash = st.session_state.pop("flash", None)
    if not flash:
        return
    kind = flash.get("kind", "info")
    if kind not in {"success", "error", "warning", "info"}:
        kind = "info"
    getattr(st, kind)(flash["message"])


def format_api_error(exc: ApiError) -> str:
    details = exc.format_details()
    message = f"{exc.message} [{exc.code}]"
    if details:
        message += f"\n\n{details}"
    return message


def show_api_error(exc: ApiError) -> None:
    st.error(format_api_error(exc))


def author_fio(author: dict[str, Any]) -> str:
    parts = [author.get("last_name"), author.get("first_name"), author.get("middle_name")]
    return " ".join(part for part in parts if part)
