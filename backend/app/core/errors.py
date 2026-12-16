from typing import Any

# Согласованные коды ошибок для SQLSTATE, выбрасываемых процедурами PL/pgSQL.
# Участник 2 реализует RAISE EXCEPTION USING ERRCODE = 'LB001' и т. д.;
# обработчик ниже сам преобразует их в HTTP-ответы единого формата.
BUSINESS_SQLSTATE_MAP: dict[str, tuple[int, str, str]] = {
    "LB001": (409, "copy_not_available", "Экземпляр недоступен для выдачи"),
    "LB002": (409, "reader_blocked", "Читатель заблокирован или неактивен"),
    "LB003": (409, "loan_limit_exceeded", "Превышен лимит одновременных выдач"),
    "LB004": (409, "reader_has_overdue", "У читателя есть просроченные выдачи"),
    "LB005": (409, "unpaid_fines_exceeded", "Превышен допустимый размер неоплаченных штрафов"),
    "LB006": (409, "reservation_not_allowed", "Бронирование недоступно"),
    "LB007": (409, "copy_not_reserved_for_reader", "Экземпляр не закреплён за этим читателем"),
    "LB008": (409, "loan_not_active", "Выдача уже закрыта или неактивна"),
    "LB009": (409, "reservation_not_active", "Бронь уже закрыта или неактивна"),
    "LB010": (409, "renewal_not_allowed", "Продление недоступно: лимит продлений или очередь на книгу"),
    "LB011": (409, "reader_has_obligations", "У читателя есть невозвращённые книги или неоплаченные штрафы"),
    "LB012": (409, "fine_not_unpaid", "Штраф уже оплачен или списан"),
}

STANDARD_SQLSTATE_MAP: dict[str, tuple[int, str, str]] = {
    "P0002": (404, "not_found", "Объект не найден"),
    "23505": (409, "conflict", "Запись с такими уникальными данными уже существует"),
    "23503": (
        409,
        "reference_violation",
        "Операция нарушает ссылочную целостность: связанная запись отсутствует или используется",
    ),
    "23001": (
        409,
        "reference_violation",
        "Операция нарушает ссылочную целостность: связанная запись используется",
    ),
    "23514": (422, "check_violation", "Данные не соответствуют ограничениям базы данных"),
    "23502": (422, "not_null_violation", "Не заполнено обязательное поле"),
    "40001": (409, "serialization_failure", "Конфликт транзакций, повторите операцию"),
    "40P01": (409, "deadlock_detected", "Взаимная блокировка транзакций, повторите операцию"),
    "55P03": (409, "lock_not_available", "Ресурс заблокирован другим запросом, повторите операцию"),
}


class ApiError(Exception):
    """Прикладная ошибка API с предсказуемым телом ответа."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details}}
