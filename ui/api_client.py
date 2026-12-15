"""HTTP-клиент Streamlit → FastAPI.

Streamlit не подключается к PostgreSQL напрямую: все операции выполняются
через REST API. Адрес API задаётся переменной окружения API_BASE_URL
(в Docker Compose: http://api:8000, локально по умолчанию http://localhost:8000).
"""

from __future__ import annotations

import os
from typing import Any

import requests

DEFAULT_TIMEOUT = 15


class ApiError(Exception):
    """Ошибка API в едином формате {"error": {"code", "message", "details"}}."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details

    def format_details(self) -> str:
        if self.details is None:
            return ""
        if isinstance(self.details, list):
            parts = []
            for item in self.details:
                if isinstance(item, dict):
                    location = ".".join(str(part) for part in item.get("loc", []) if part != "body")
                    message = item.get("msg", "")
                    parts.append(f"{location}: {message}" if location else message)
                else:
                    parts.append(str(item))
            return "; ".join(parts)
        if isinstance(self.details, dict):
            return ", ".join(f"{key}: {value}" for key, value in self.details.items())
        return str(self.details)


def get_api_base_url() -> str:
    return os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")


def _clean_params(params: dict[str, Any] | None) -> dict[str, Any]:
    if not params:
        return {}
    return {key: value for key, value in params.items() if value is not None and value != ""}


def request(
    method: str,
    path: str,
    *,
    token: str | None = None,
    params: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
) -> Any:
    url = f"{get_api_base_url()}{path}"
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        response = requests.request(
            method,
            url,
            headers=headers,
            params=_clean_params(params),
            json=payload,
            timeout=DEFAULT_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise ApiError(
            0,
            "network_error",
            f"Не удалось подключиться к API ({url}). Проверьте, что backend запущен.",
            str(exc),
        ) from exc

    if response.status_code == 204:
        return None

    try:
        data = response.json()
    except ValueError:
        data = None

    if response.status_code >= 400:
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict):
            raise ApiError(
                response.status_code,
                str(error.get("code", "http_error")),
                str(error.get("message", "Ошибка API")),
                error.get("details"),
            )
        raise ApiError(response.status_code, "http_error", f"Ошибка API (HTTP {response.status_code})")

    return data


def login(login_value: str, password: str) -> dict[str, Any]:
    return request("POST", "/api/v1/auth/login", payload={"login": login_value, "password": password})


def get(
    path: str,
    *,
    token: str | None = None,
    params: dict[str, Any] | None = None,
) -> Any:
    return request("GET", path, token=token, params=params)


def post(path: str, payload: dict[str, Any], *, token: str) -> Any:
    return request("POST", path, token=token, payload=payload)


def patch(path: str, payload: dict[str, Any], *, token: str) -> Any:
    return request("PATCH", path, token=token, payload=payload)


def delete(path: str, *, token: str) -> Any:
    return request("DELETE", path, token=token)


def get_all_items(
    path: str,
    *,
    token: str | None = None,
    params: dict[str, Any] | None = None,
    page_size: int = 100,
    max_pages: int = 30,
) -> list[dict[str, Any]]:
    """Загружает все страницы списочного endpoint-а (для выпадающих списков UI)."""
    base_params = dict(params or {})
    items: list[dict[str, Any]] = []
    page = 1
    while page <= max_pages:
        response = get(
            path,
            token=token,
            params={**base_params, "page": page, "page_size": page_size},
        )
        page_items = response.get("items", [])
        items.extend(page_items)
        total_pages = int(response.get("pages", 0))
        if page >= total_pages or not page_items:
            break
        page += 1
    return items
