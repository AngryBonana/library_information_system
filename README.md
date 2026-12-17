# Информационная система библиотеки

Курсовой проект по дисциплине «Информационные системы»: единая библиотека (без филиалов) с
электронным каталогом, учётом физического фонда, обслуживанием читателей, бронированием,
штрафами и аналитикой.

Проект разделён между тремя участниками; в репозитории реализованы все три среза:

- **участник 1** — схема БД, генератор и пакетный загрузчик данных, REST API каталога и фонда,
  Streamlit-интерфейс каталога и управления фондом, инфраструктура Docker Compose и базовые тесты;
- **участник 2** — обслуживание читателей (выдача, возврат, брони, штрафы) на PL/pgSQL, триггеры
  и аудит, атомарные многотабличные операции, защита от аномалий параллелизма, API/UI обслуживания
  и читателей;
- **участник 3** — аналитические представления и материализованные представления, каталог
  SQL-запросов `db/queries/`, индексы и `EXPLAIN (ANALYZE, BUFFERS)` на perf-БД, администрирование
  и аудит-API, отчётные API, читательский кабинет, Streamlit-страницы кабинета/отчётов/админки,
  CI и финальная ревизия прав.

План и матрица соответствия требованиям ТЗ — в [`TODO.md`](TODO.md); детали аналитики и
производительности — в [`docs/analytics.md`](docs/analytics.md) и
[`docs/performance.md`](docs/performance.md).

## Содержание

- [Архитектура](#архитектура)
- [Быстрый старт: Docker Compose](#быстрый-старт-docker-compose)
- [Локальный запуск без Docker](#локальный-запуск-без-docker)
- [Демонстрационные данные и учётные записи](#демонстрационные-данные-и-учётные-записи)
- [Структура репозитория](#структура-репозитория)
- [База данных](#база-данных)
- [REST API](#rest-api)
- [Миграции Alembic](#миграции-alembic)
- [Генератор данных и пакетный загрузчик](#генератор-данных-и-пакетный-загрузчик)
- [Тесты и линтеры](#тесты-и-линтеры)
- [Веб-интерфейс Streamlit](#веб-интерфейс-streamlit)
- [Docker и инфраструктура](#docker-и-инфраструктура)
- [Соглашения разработки и зоны ответственности](#соглашения-разработки-и-зоны-ответственности)
- [Статус проверки и известные ограничения](#статус-проверки-и-известные-ограничения)
- [Обслуживание читателей (участник 2)](#обслуживание-читателей-участник-2)
- [Аналитика, отчёты и администрирование (участник 3)](#аналитика-отчёты-и-администрирование-участник-3)

## Архитектура

```text
┌──────────────┐   HTTP/JSON + Bearer JWT   ┌──────────────┐   SQLAlchemy async/psycopg   ┌────────────┐
│  Streamlit   │ ─────────────────────────▶ │   FastAPI    │ ───────────────────────────▶ │ PostgreSQL │
│  (ui/)       │ ◀───────────────────────── │  (backend/)  │ ◀─────────────────────────── │  (db/)     │
└──────────────┘                            └──────────────┘                              └────────────┘
       │                                            │                                            ▲
       └── только HTTP, без доступа к БД            └── скрипты генерации/загрузки (owner DSN) ──┘
```

- **UI (Streamlit)** общается с backend только по HTTP через `requests`; прямого подключения к
  PostgreSQL нет. JWT-токен и данные пользователя хранятся в `st.session_state`.
- **Backend (FastAPI)** — асинхронный SQLAlchemy 2 + psycopg 3, JWT-аутентификация (HS256),
  роли `reader`, `librarian`, `admin`, валидация Pydantic, единый формат ошибок и пагинации.
- **PostgreSQL** — 13 предметных и 3 служебные таблицы, ограничения целостности и частичные
  уникальные индексы. Миграции и служебные скрипты работают от роли-владельца схемы;
  API — от минимально привилегированной роли приложения `library_app`.
- **Docker Compose** поднимает `db`, одноразовый сервис миграций `migrate`, `api` и `ui`
  с healthcheck-зависимостями.

Стек: Python 3.12+ (backend проверен на 3.14, UI — на 3.12), FastAPI, SQLAlchemy 2, psycopg 3,
Alembic, Pydantic Settings, PyJWT, pwdlib/Argon2, PostgreSQL 18 (требуется поддержка ICU),
Streamlit, uv, pytest, ruff, Docker Compose.

## Быстрый старт: Docker Compose

Требуется Docker с плагином Compose v2.

1. Создайте файл окружения и замените пароли и `JWT_SECRET` на свои:

   ```bash
   cp .env.example .env
   ```

   Обязательные переменные (Compose остановится, если они не заданы): `POSTGRES_PASSWORD`,
   `LIBRARY_APP_PASSWORD`, `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `JWT_SECRET`.
   Внутри Compose хосты — `db`, `api`, `ui`; UI получает `API_BASE_URL=http://api:8000`.

   Если порт `5432` на хосте уже занят локальной PostgreSQL, задайте в `.env`, например,
   `POSTGRES_PORT=5433`. Корневые DSN из `.env` при этом должны указывать на `db:5432`
   (локальные `localhost`/`library_dev` для Compose не подходят). Удобно держать отдельный
   gitignored-файл (например, `.env.docker`) и передавать его явно:
   `docker compose --env-file .env.docker up -d --build`.

2. Соберите и запустите сервисы:

   ```bash
   docker compose up -d --build
   ```

   Что происходит при первом запуске:

   - `db` (`postgres:18-alpine`) инициализирует кластер и выполняет
     `db/postgres/init/01-create-app-role.sh` — создаёт роль `library_app` без прав владельца
     (`LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE`) и выдаёт `CONNECT` на БД;
   - `migrate` один раз выполняет `alembic upgrade head` (миграции `0001`–`0003`): создаёт
     таблицы, PL/pgSQL-функции и триггеры, представления/MV, индексы и выдаёт права роли
     `library_app`;
   - `api` стартует после успешной миграции и отвечает на `/health`;
   - `ui` стартует после healthcheck API.

3. Заполните БД демонстрационными данными и обновите материализованные представления (через
   сервис `migrate`, у которого есть DSN владельца схемы):

   ```bash
   docker compose run --rm migrate python -m scripts.generate_data --profile demo --reset
   docker compose run --rm migrate python -m scripts.refresh_analytics
   ```

4. Откройте:

   - веб-интерфейс: <http://localhost:8501>
   - API: <http://localhost:8000>
   - Swagger UI: <http://localhost:8000/docs>
   - проверка состояния: <http://localhost:8000/health>

5. Полезные команды:

   ```bash
   docker compose logs -f api ui          # логи
   docker compose ps                      # состояние сервисов
   docker compose run --rm migrate python -m scripts.refresh_analytics  # обновить MV
   docker compose down                    # остановить (данные сохраняются в volume)
   docker compose down -v                 # остановить и удалить БД (init-скрипт выполнится заново)
   ```

> **Важно:** init-скрипт PostgreSQL выполняется только при создании нового volume
> `postgres_data`. Если volume уже существует, роль `library_app` не пересоздаётся; смена
> паролей в `.env` не меняет пароли в уже созданном кластере. Для чистого пересоздания
> используйте `docker compose down -v`. Права роли `library_app` выдаются миграцией `0001`,
> только если роль существует на момент её выполнения.

## Локальный запуск без Docker

Понадобится PostgreSQL 17+ (в проекте проверено на 18.6), собранный с поддержкой ICU
(коллация `und-x-icu` используется для регистронезависимого поиска по кириллице).

### 1. База данных и роли

Создайте БД, владельца схемы и роль приложения (пример для `psql`):

```sql
CREATE ROLE library_owner LOGIN CREATEDB PASSWORD 'owner-password';
CREATE ROLE library_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD 'app-password';
CREATE DATABASE library OWNER library_owner;
GRANT CONNECT ON DATABASE library TO library_app;
```

В Docker роль `library_app` создаёт скрипт `db/postgres/init/01-create-app-role.sh`; локально
можно выполнить его вручную, задав `POSTGRES_USER`, `POSTGRES_DB`, `LIBRARY_APP_USER`,
`LIBRARY_APP_PASSWORD` и параметры подключения `PGHOST`/`PGPORT`. Роль приложения должна
существовать **до** выполнения `alembic upgrade head`, иначе миграция пропустит выдачу прав.
Право `CREATEDB` у роли-владельца нужно для автотестов (они сами пересоздают тестовую БД);
в Docker Compose роль `POSTGRES_USER` и так является суперпользователем.

### 2. Корневой `.env`

Скопируйте `.env.example` в `.env` и раскомментируйте/подставьте локальные DSN с `localhost`
(а не `db`):

```dotenv
DATABASE_URL=postgresql+psycopg://library_app:app-password@localhost:5432/library
MIGRATION_DATABASE_URL=postgresql+psycopg://library_owner:owner-password@localhost:5432/library
JWT_SECRET=change-me-to-a-long-random-secret-string
```

Корневой `.env` автоматически читают настройки API (`app/core/config.py`), Alembic
(`alembic/env.py`) и скрипты (`scripts/generate_data.py`, `scripts/load_batch.py`,
`scripts/refresh_analytics.py`). Явно
заданные переменные окружения имеют приоритет над `.env`. Переменную `API_BASE_URL`
в корневом `.env` оставляйте равной `http://api:8000` (её использует контейнер `ui` в
Compose); для локального запуска Streamlit задайте `API_BASE_URL=http://localhost:8000`
в окружении оболочки (см. ниже).

### 3. Backend

Нужен [uv](https://docs.astral.sh/uv/) и Python 3.12–3.14.

```bash
cd backend
uv sync
uv run alembic upgrade head
uv run python -m scripts.generate_data --profile demo --reset
uv run python -m scripts.refresh_analytics
uv run python run_dev.py
```

На Windows запускайте API через `run_dev.py`: асинхронный psycopg не поддерживает
`ProactorEventLoop`, который uvicorn включает по умолчанию, поэтому `run_dev.py` создаёт цикл
через `asyncio.SelectorEventLoop`. На Linux/macOS можно использовать и обычный
`uv run uvicorn app.main:app --reload`.

### 4. UI

```bash
cd ui
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# bash: export API_BASE_URL=http://localhost:8000
# PowerShell: $env:API_BASE_URL="http://localhost:8000"
streamlit run app.py
```

`ui/api_client.py` читает `API_BASE_URL` только из переменных окружения процесса (корневой
`.env` Streamlit не разбирает); по умолчанию используется `http://localhost:8000`.

## Демонстрационные данные и учётные записи

Генератор детерминирован (`--seed 42` по умолчанию) и создаёт реалистичные справочники,
книги, экземпляры, читателей, сотрудников, историю выдач/возвратов, активные выдачи,
брони всех статусов и штрафы.

Профиль `demo` создаёт **3698 записей** в основных таблицах (20 издательств, 12 категорий,
60 авторов, 250 книг, экземпляры, 250 читателей, 8 сотрудников, выдачи, брони, штрафы).
Профиль `perf` создаёт **457 022 записи** в основных таблицах (12 000 книг, 41 898
экземпляров, 240 279 выдач, 220 000 возвратов, 20 000 читателей, 25 000 броней, 99 536
штрафов и др.) и предназначен для **отдельной** БД нагрузочного тестирования.

Демо-учётные записи (пароль по умолчанию `demo12345`, задаётся `DEMO_PASSWORD` или
`--demo-password` при генерации; в БД хранится только Argon2-хеш):

| Роль | Логин | Пароль | Примечание |
|---|---|---|---|
| администратор | `admin@library.local` | `demo12345` | полный доступ к управлению фондом |
| библиотекарь | `librarian01@library.local` | `demo12345` | доступ к управлению фондом |
| читатель | `reader00003@example.com` | `demo12345` | активный читатель, видит каталог |
| читатель | `reader00001@example.com` | `demo12345` | заблокирован (`is_active = false`), вход запрещён |
| читатель | `reader00002@example.com` | `demo12345` | в архиве (`is_active = false`), вход запрещён |

## Структура репозитория

```text
.
├── .env.example                  # шаблон окружения (секреты в git не попадают)
├── .dockerignore
├── .github/workflows/ci.yml      # CI: PostgreSQL 18, alembic, ruff, pytest
├── docker-compose.yml            # db, migrate, api, ui
├── README.md
├── TODO.md                       # план/статус срезов и матрица соответствия ТЗ
├── db/
│   ├── schema.sql                # актуальный DDL: 16 таблиц + объекты 0002/0003
│   ├── schema_0001.sql           # замороженный снимок для миграции 0001
│   ├── er.dbml                   # ER-диаграмма: таблицы, views, MV
│   ├── sql/
│   │   ├── 0002_circulation.sql  # PL/pgSQL-функции, триггеры, аудит (P2)
│   │   └── 0003_analytics.sql    # индексы, views/MV, admin-функции (P3)
│   ├── queries/                  # 12 аналитических SQL-запросов (01–12)
│   ├── perf/explain_queries.sql  # воспроизводимый набор EXPLAIN до/после
│   └── postgres/init/
│       └── 01-create-app-role.sh # создание роли library_app при инициализации БД
├── docs/
│   ├── analytics.md              # каталог запросов, view/MV, результаты demo/perf
│   ├── concurrency.md            # аномалия параллелизма и её предотвращение (P2)
│   ├── performance.md            # индексы и EXPLAIN (ANALYZE, BUFFERS) (P3)
│   ├── ER.png
│   ├── Техническое_задание_итоговый_курсовой_проект.pdf
│   └── examples/                 # примеры CSV для пакетного загрузчика
│       ├── books.csv
│       └── copies.csv
├── backend/
│   ├── Dockerfile
│   ├── pyproject.toml            # зависимости, pytest, ruff
│   ├── uv.lock
│   ├── alembic.ini
│   ├── run_dev.py                # локальный запуск API (Windows-safe event loop)
│   ├── alembic/
│   │   ├── env.py                # читает MIGRATION_DATABASE_URL / .env
│   │   └── versions/
│   │       ├── 0001_initial_schema.py
│   │       ├── 0002_circulation.py
│   │       └── 0003_analytics.py
│   ├── app/
│   │   ├── main.py               # FastAPI, OpenAPI, подключение роутеров
│   │   ├── core/                 # конфиг, безопасность, пароли, ошибки, обработчики
│   │   ├── db/                   # Base, асинхронный engine/session
│   │   ├── models/               # ORM: каталог, UserAccount, циркуляция
│   │   ├── schemas/              # Pydantic-схемы, администрирование, отчёты
│   │   ├── services/             # catalog.py, circulation.py (call_db, paginate)
│   │   └── api/
│   │       ├── deps.py           # JWT, роли StaffUser/AdminUser/ReaderUser
│   │       └── routes/           # health, auth, publishers, authors, categories,
│   │                             # books, copies, readers, loans, reservations, fines,
│   │                             # cabinet, reports, admin
│   ├── scripts/
│   │   ├── generate_data.py      # генератор demo/perf
│   │   ├── load_batch.py         # пакетная загрузка CSV (books/copies) + load_errors
│   │   └── refresh_analytics.py  # REFRESH MATERIALIZED VIEW CONCURRENTLY (owner DSN)
│   └── tests/                    # 52 интеграционных теста на реальном PostgreSQL
└── ui/
    ├── Dockerfile
    ├── requirements.txt
    ├── app.py                    # вход, ролевая навигация, смена пароля, выход
    ├── api_client.py             # HTTP-клиент к FastAPI, ApiError
    ├── ui_helpers.py             # роли, словари статусов, ошибки, flash
    ├── page_catalog.py           # каталог: поиск, фильтры, сортировка, пагинация
    ├── page_fund.py              # управление фондом (librarian/admin)
    ├── page_service.py           # обслуживание: выдачи, брони, штрафы (staff)
    ├── page_readers.py           # читатели (staff)
    ├── page_cabinet.py           # личный кабинет читателя (reader)
    ├── page_reports.py           # отчёты и аналитика (staff/admin)
    └── page_admin.py             # сотрудники, учётные записи, аудит (admin)
```

## База данных

### Состав схемы

Канонический источник DDL — `db/schema.sql` (13 предметных + 3 служебные таблицы).

| Таблица | Тип | Назначение и основные связи |
|---|---|---|
| `publishers` | предметная | Издательства; 1:M `books`. `name` уникально, `website` проверяется на `http(s)://`. |
| `authors` | предметная | Авторы; M:N с `books` через `book_authors`. |
| `categories` | предметная | Жанры/категории; 1:M `books`, `name` уникально. |
| `books` | предметная | Библиотечные записи книг; FK на издательство и категорию, ISBN уникален (NULL допустим), год 1400–2100. |
| `book_authors` | предметная | M:N книга ↔ автор; PK `(book_id, author_id)`, `UNIQUE (book_id, author_order)` — порядок соавторства. |
| `book_copies` | предметная | Физические экземпляры; 1:M от `books`; уникальные `inventory_number` и `barcode`; статус и состояние. |
| `reader_categories` | предметная | Категории читателей с правилами: лимит активных выдач, срок выдачи, дневной штраф, допустимый неоплаченный штраф. |
| `readers` | предметная | Читатели; FK на категорию, связь 1:0..1 с `user_accounts`. |
| `employees` | предметная | Сотрудники (библиотекари, администраторы, методисты); 1:0..1 с `user_accounts`. |
| `loans` | предметная | Выдачи экземпляров читателям; статусы `active`/`returned`/`lost`, `due_at > issued_at`. |
| `loan_returns` | предметная | Факт возврата; связь 1:0..1 с `loans` через общий PK `loan_id`; состояние возврата `good`/`worn`/`damaged`. |
| `reservations` | предметная | Очередь бронирований; состояние `waiting → ready → fulfilled | cancelled | expired`, закреплённый экземпляр, срок хранения, связь с выдачей. |
| `fines` | предметная | Штрафы (`overdue`/`damage`/`loss`/`other`, сумма > 0, статус `unpaid`/`paid`/`waived`), опциональная связь с выдачей. |
| `user_accounts` | служебная | Учётные записи для входа: логин, Argon2-хеш, роль `reader`/`librarian`/`admin`, ссылка на читателя или сотрудника. |
| `audit_log` | служебная | Журнал аудита изменений (заполняется триггерами участника 2); без FK, хранит `old_data`/`new_data` в `jsonb`. |
| `load_errors` | служебная | Журнал отклонённых строк пакетной загрузки: `batch_id`, файл, номер строки, сущность, сырые данные, ошибка. |

### Ключевые ограничения и соглашения

- Первичные ключи — `bigint GENERATED ALWAYS AS IDENTITY`; даты-время — `timestamptz`,
  денежные суммы — `numeric(10, 2)`.
- Внешние ключи по умолчанию — `ON UPDATE CASCADE ON DELETE RESTRICT`. Исключения с
  `ON DELETE CASCADE`: `book_authors.book_id` (соавторы книги — часть книги) и
  `user_accounts.reader_id` / `user_accounts.employee_id` (учётная запись удаляется вместе
  с профилем).
- Частичные уникальные индексы (обеспечивают бизнес-инварианты на уровне БД):
  - `loans_one_active_per_copy_uq` — не более одной активной выдачи экземпляра;
  - `reservations_one_active_per_reader_book_uq` — одна активная (`waiting`/`ready`) бронь
    книги читателем;
  - `reservations_one_ready_per_copy_uq` — экземпляр закреплён не более чем за одной
    готовой бронью;
  - `fines_one_overdue_per_loan_uq` — один автоматический штраф за просрочку на выдачу.
- Связь `loans` ↔ `loan_returns` — 1:0..1: `loan_returns.loan_id` одновременно PK и FK.
- Нетривиальные `CHECK`-ограничения: `reservations_state_chk` (согласованность полей по
  статусам), `fines_processing_state_chk` (для `paid`/`waived` обязательны `closed_at` и
  `processed_by`), `user_accounts_role_link_chk` (роль определяет, какая ссылка заполнена),
  `book_authors_order_chk`/`book_authors_order_uq`, проверки форматов ISBN, сайта, e-mail,
  языка и непустых строк.
- `book_copies.status` (`available`, `loaned`, `reserved`, `written_off`, `lost`) —
  контролируемая денормализация. Участник 1 при создании экземпляра через API и загрузчик
  всегда выставляет `available` (статус не редактируется через PATCH), а генератор создаёт
  согласованные состояния. Поддержание статуса при выдаче, возврате, бронировании и списании
  реализует участник 2 через процедуры/триггеры.

### Представления, MV и функции

- Обычные представления (миграция `0003`): `v_book_availability`, `v_active_loan_details`,
  `v_reader_debts`, `v_reservation_queue`. В них нет `password_hash` и служебных секретов.
- Материализованные представления: `mv_popular_books` (уникальный индекс по `book_id`) и
  `mv_library_monthly_stats` (уникальный индекс по `month`); обновляются через
  `REFRESH MATERIALIZED VIEW CONCURRENTLY` функцией `refresh_analytics()` или скриптом
  `scripts.refresh_analytics`.
- Функции обслуживания и администрирования: `refresh_analytics()`, `get_audit_log(...)`,
  `count_audit_log(...)`, `set_account_password(bigint, text)` — `SECURITY DEFINER` с
  фиксированным `search_path = public, pg_temp`.
- Бизнес-функции и триггеры циркуляции перечислены в разделе
  [«Обслуживание читателей (участник 2)»](#обслуживание-читателей-участник-2), аналитические
  запросы — в [`docs/analytics.md`](docs/analytics.md).

### Роли и права доступа

| Роль | Назначение | Права |
|---|---|---|
| `library_owner` (`POSTGRES_USER`) | Владелец схемы | DDL, миграции, генерация данных, загрузка CSV, обслуживание MV, владение всеми объектами. |
| `library_app` (`LIBRARY_APP_USER`) | Роль API и UI-запросов | `USAGE` на `public`; `SELECT/INSERT/UPDATE/DELETE` на `publishers`, `authors`, `categories`, `books`, `book_authors`, `book_copies`; `SELECT` на `readers`, `reader_categories`, `employees`, `loans`, `loan_returns`, `reservations`, `fines`, `user_accounts`; `UPDATE (last_login_at)` на `user_accounts`; `USAGE/SELECT` на последовательности (миграция `0001`). Дополнительно: `EXECUTE` на 12 бизнес-функций и `INSERT/UPDATE` на `readers` (`0002`); `SELECT` на 4 view и 2 MV, `INSERT/UPDATE/DELETE` на `employees`, колоночные `INSERT`/`UPDATE` на `user_accounts` (без `UPDATE(password_hash)`), `EXECUTE` на `refresh_analytics`, `get_audit_log`, `count_audit_log`, `set_account_password` (`0003`). Нет прав на `audit_log`, `load_errors`, DDL и владение объектами. |

Роль приложения создаётся скриптом `db/postgres/init/01-create-app-role.sh` (Compose) или
вручную; миграции выдают права, если роль существует. Новые таблицы, представления,
функции и процедуры добавляются **вместе с явными `GRANT`/`EXECUTE`** в новых миграциях.
Прямого доступа к `audit_log`/`load_errors` у приложения нет: аудит читается через
`SECURITY DEFINER` функции, а пароль меняется через `set_account_password`. Генератор,
загрузчик и CLI обновления MV требуют DSN владельца (`MIGRATION_DATABASE_URL`), так как
пишут в служебные таблицы, таблицы обслуживания или владеют MV.

### ER-диаграмма

- `db/er.dbml` — для импорта в [dbdiagram.io](https://dbdiagram.io) / dbdocs.io.
- `db/schema.sql` — готовый PostgreSQL DDL для импорта в drawDB, ChartDB и аналогичные
  сервисы, а также справочник для команды.
- При изменении схемы (миграции `0002+`) обновляйте оба файла и `db/schema.sql` как
  канонический DDL.

## REST API

Базовый префикс бизнес-эндпоинтов — `/api/v1`; `/health` расположен в корне. OpenAPI:
`/openapi.json`, интерактивная документация — `/docs` (Swagger UI) и `/redoc`.

### Аутентификация и роли

- `POST /api/v1/auth/login` принимает `{ "login": "...", "password": "..." }`, ищет логин
  регистронезависимо, проверяет Argon2-хеш и `is_active`, обновляет `last_login_at` и
  возвращает `{ "access_token", "token_type": "bearer", "user": {...} }`.
- JWT подписывается HS256 секретом `JWT_SECRET` (минимум 16 символов), время жизни —
  `ACCESS_TOKEN_EXPIRE_MINUTES` (по умолчанию 60 минут). В токене `sub` = `user_id`, `role`.
- `GET /api/v1/auth/me` проверяет Bearer-токен и заново загружает пользователя из БД
  (отключённая учётная запись получает `401 invalid_token`).
- `POST /api/v1/auth/password` меняет собственный пароль: проверяет текущий пароль
  (`400 invalid_current_password`), хеширует новый (Argon2, минимум 8 символов) и записывает
  хеш через `SECURITY DEFINER set_account_password`; прямого `UPDATE(password_hash)` у роли
  приложения нет.
- Роли: `reader`, `librarian`, `admin`. Чтение каталога публично, изменение каталога и
  фонда и обслуживание — `librarian`/`admin` (`StaffUser`, иначе `403 forbidden`),
  администрирование — только `admin` (`AdminUser`), читательский кабинет — только `reader`
  (`ReaderUser`). Отчётные API доступны `librarian`/`admin`, обновление MV — только `admin`.
- В UI токен и объект пользователя хранятся в `st.session_state` (`auth_token`, `auth_user`).

### Эндпоинты

| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/health` | публичный | Проверка API и БД; при недоступной БД — `503 database_unavailable`. |
| POST | `/api/v1/auth/login` | публичный | Вход, выдача JWT. |
| GET | `/api/v1/auth/me` | аутентификация | Текущий пользователь. |
| GET | `/api/v1/publishers` | публичный | Список (`q` по названию/городу, `sort`, `order`, пагинация). |
| POST | `/api/v1/publishers` | staff | Создать издательство. |
| GET/PATCH/DELETE | `/api/v1/publishers/{publisher_id}` | GET — публичный, PATCH/DELETE — staff | Чтение, изменение, удаление. |
| GET | `/api/v1/authors` | публичный | Список (`q` по ФИО, `sort` по `last_name`/`first_name`/`author_id`). |
| POST | `/api/v1/authors` | staff | Создать автора. |
| GET/PATCH/DELETE | `/api/v1/authors/{author_id}` | GET — публичный, PATCH/DELETE — staff | Чтение, изменение, удаление. |
| GET | `/api/v1/categories` | публичный | Список (`q` по названию). |
| POST | `/api/v1/categories` | staff | Создать категорию. |
| GET/PATCH/DELETE | `/api/v1/categories/{category_id}` | GET — публичный, PATCH/DELETE — staff | Чтение, изменение, удаление. |
| GET | `/api/v1/books` | публичный | Каталог с фильтрами, сортировкой и пагинацией (см. ниже). |
| POST | `/api/v1/books` | staff | Создать книгу с упорядоченным списком `author_ids`. |
| GET/PATCH/DELETE | `/api/v1/books/{book_id}` | GET — публичный, PATCH/DELETE — staff | Чтение, изменение (включая замену авторов), удаление. |
| GET | `/api/v1/copies` | публичный | Экземпляры фонда (`book_id`, `status`, `copy_condition`, `q`, `sort`, `order`, пагинация). |
| POST | `/api/v1/books/{book_id}/copies` | staff | Добавить экземпляр (создаётся со статусом `available`). |
| GET | `/api/v1/copies/{copy_id}` | публичный | Экземпляр по ID (с названием книги). |
| PATCH | `/api/v1/copies/{copy_id}` | staff | Изменить учётные данные экземпляра (статус не меняется). |
| DELETE | `/api/v1/copies/{copy_id}` | staff | Удалить только доступный экземпляр без истории. |
| POST | `/api/v1/auth/password` | аутентификация | Сменить собственный пароль (`current_password`, `new_password` ≥ 8). |
| GET | `/api/v1/cabinet/profile` | reader | Профиль, категория, лимиты, активные выдачи/просрочки, долг. |
| GET | `/api/v1/cabinet/loans` | reader | Только свои выдачи (`status`, `overdue`, пагинация). |
| GET/POST | `/api/v1/cabinet/reservations` | reader | Свои брони (`status`, пагинация) / забронировать книгу (`book_id`). |
| POST | `/api/v1/cabinet/reservations/{id}/cancel` | reader | Отменить собственную активную бронь. |
| GET | `/api/v1/cabinet/fines` | reader | Свои штрафы (`status`, пагинация). |
| GET | `/api/v1/reports/summary` | staff | Сводка по фонду, выдачам, читателям, броням и штрафам. |
| GET | `/api/v1/reports/fund` | staff | Фонд по категориям (`category_id`) с долей доступных. |
| GET | `/api/v1/reports/popular-books` | staff | Рейтинг книг из `mv_popular_books` (`q`, `category_name`, `sort`, `order`, пагинация). |
| GET | `/api/v1/reports/popular-authors` | staff | Популярность авторов за период (`days`, `limit`). |
| GET | `/api/v1/reports/overdue` | staff | Просроченные выдачи (`reader_category_id`, `min_days`, пагинация). |
| GET | `/api/v1/reports/debtors` | staff | Должники из `v_reader_debts` (`only_over_limit`, `reader_category_id`, пагинация). |
| GET | `/api/v1/reports/monthly` | staff | Помесячная динамика из `mv_library_monthly_stats` (`months`). |
| GET | `/api/v1/reports/reservations` | staff | Эффективность бронирований и конверсия. |
| POST | `/api/v1/reports/refresh` | admin | Обновить оба MV через `refresh_analytics()`. |
| GET/POST | `/api/v1/admin/employees` | admin | Список (`q`, `dismissed`, `sort`, пагинация) / создать сотрудника. |
| GET/PATCH/DELETE | `/api/v1/admin/employees/{id}` | admin | Чтение, изменение, удаление сотрудника. |
| GET/POST | `/api/v1/admin/accounts` | admin | Список учётных записей (`q`, `role`, `is_active`, `reader_id`, `employee_id`, `sort`) / создать. |
| GET/PATCH | `/api/v1/admin/accounts/{id}` | admin | Чтение / изменение роли, привязки, логина, `is_active` (нельзя отключить/сменить роль себе). |
| POST | `/api/v1/admin/accounts/{id}/reset-password` | admin | Сброс пароля (`new_password` ≥ 8) через `set_account_password`. |
| GET | `/api/v1/admin/audit` | admin | Журнал аудита через `get_audit_log`/`count_audit_log` (`entity_name`, `entity_id`, `operation`, `changed_from`, `changed_to`, `app_user_id`, пагинация). |

Эндпоинты обслуживания читателей (`/readers`, `/loans`, `/reservations`, `/fines` и др.)
описаны в разделе [«Обслуживание читателей (участник 2)»](#обслуживание-читателей-участник-2).

Параметры `GET /api/v1/books`: `q` (название, подзаголовок, ISBN), `author_id`,
`category_id`, `publisher_id`, `year_from`, `year_to` (1400–2100, `year_from <= year_to`),
`available` (`true` — есть хотя бы один экземпляр в статусе `available`, `false` — нет),
`sort` (`book_id`, `title`, `publication_year`, `added_at`; по умолчанию `added_at`),
`order` (`asc`/`desc`; по умолчанию `desc`), `page` (с 1), `page_size` (1–100, по умолчанию 20).
Книга возвращается с издательством, категорией, упорядоченными авторами и счётчиками
`copies_total` / `copies_available`.

Поиск по подстроке экранирует `%`, `_`, `\` и выполняется через
`app/services/catalog.py:ilike_ci()` с явной ICU-коллацией `und-x-icu`, поэтому
регистронезависимый поиск по кириллице работает и в кластерах с C/POSIX-локалью
(требуется PostgreSQL с ICU).

### Пагинация и формат ответа

Списки возвращают конверт:

```json
{
  "items": [],
  "page": 1,
  "page_size": 20,
  "total": 0,
  "pages": 0
}
```

`pages = ceil(total / page_size)` при `total > 0`, иначе `0`. При `page > pages` API не
подменяет страницу автоматически (UI сам корректирует номер страницы).

### Ошибки и SQLSTATE

Все ошибки возвращаются в едином формате:

```json
{
  "error": {
    "code": "conflict",
    "message": "Запись с такими уникальными данными уже существует",
    "details": null
  }
}
```

Обработчики (`app/core/exception_handlers.py`) преобразуют `ApiError`, ошибки валидации
FastAPI (`422 validation_error` со списком `details`), HTTP-исключения и `DBAPIError`.
Для ошибок PostgreSQL сопоставление SQLSTATE задано в `app/core/errors.py`:

| SQLSTATE | HTTP | `code` | Когда возникает |
|---|---|---|---|
| `23505` | 409 | `conflict` | Нарушение `UNIQUE`/частичного уникального индекса. |
| `23503` | 409 | `reference_violation` | Нарушение FK (ссылка на отсутствующую запись или удаление используемой). |
| `23001` | 409 | `reference_violation` | `RESTRICT` при удалении связанной записи. |
| `23514` | 422 | `check_violation` | Нарушение `CHECK`. |
| `23502` | 422 | `not_null_violation` | `NULL` в обязательном поле. |
| `P0002` | 404 | `not_found` | Объект не найден (в т. ч. из функций). |
| `40001` | 409 | `serialization_failure` | Конфликт сериализации транзакций. |
| `40P01` | 409 | `deadlock_detected` | Взаимная блокировка. |
| `55P03` | 409 | `lock_not_available` | Недоступная блокировка. |

Бизнес-коды процедур (`RAISE EXCEPTION USING ERRCODE = 'LB00N'`) сведены в
`BUSINESS_SQLSTATE_MAP`:

| SQLSTATE | HTTP | `code` | Смысл |
|---|---|---|---|
| `LB001` | 409 | `copy_not_available` | Экземпляр недоступен для выдачи. |
| `LB002` | 409 | `reader_blocked` | Читатель заблокирован или неактивен. |
| `LB003` | 409 | `loan_limit_exceeded` | Превышен лимит одновременных выдач. |
| `LB004` | 409 | `reader_has_overdue` | Есть просроченные выдачи. |
| `LB005` | 409 | `unpaid_fines_exceeded` | Превышен допустимый размер неоплаченных штрафов. |
| `LB006` | 409 | `reservation_not_allowed` | Бронирование недоступно. |
| `LB007` | 409 | `copy_not_reserved_for_reader` | Экземпляр не закреплён за этим читателем. |
| `LB008` | 409 | `loan_not_active` | Выдача уже закрыта или неактивна. |
| `LB009` | 409 | `reservation_not_active` | Бронь уже закрыта или неактивна. |
| `LB010` | 409 | `renewal_not_allowed` | Продление недоступно: лимит продлений или очередь на книгу. |
| `LB011` | 409 | `reader_has_obligations` | У читателя есть невозвращённые книги или неоплаченные штрафы. |
| `LB012` | 409 | `fine_not_unpaid` | Штраф уже оплачен или списан. |

Прочие прикладные коды API: `validation_error` (422), `not_found` (404), `forbidden` (403),
`not_authenticated`/`invalid_token`/`invalid_credentials` (401), `invalid_current_password`
(400, неверный текущий пароль), `cannot_deactivate_self`/`cannot_change_own_role` (409,
защита собственной учётной записи администратора), `reference_not_found` (422, не найден
автор/справочник/читатель/сотрудник), `copy_in_use` (409, попытка удалить недоступный
экземпляр), `database_unavailable` (503), `database_error` (500).
Если SQLSTATE не сопоставлен, возвращается `500 database_error` и ошибка логируется.

### Правила удаления

- Издательство, категория или автор, на которых ссылаются книги/связи, не удаляются:
  FK `ON DELETE RESTRICT` → `409 reference_violation`.
- Книгу можно удалить, только если у неё нет экземпляров, броней и истории выдач; связи
  `book_authors` удаляются каскадно. Иначе — `409 reference_violation`.
- Экземпляр удаляется, только если его статус `available` (иначе API возвращает
  `409 copy_in_use`); при наличии истории выдач/броней срабатывает FK `RESTRICT` →
  `409 reference_violation`. Для остальных случаев предусмотрено списание (участник 2).
- При удалении книги/автора/издательства/категории/экземпляра через API возвращается
  `204 No Content`.

## Миграции Alembic

- Конфигурация: `backend/alembic.ini`, `backend/alembic/env.py`. URL берётся из
  `MIGRATION_DATABASE_URL`, иначе `DATABASE_URL`, иначе `sqlalchemy.url`; префиксы
  `postgresql://` нормализуются на `postgresql+psycopg://`.
- `0001_initial_schema` читает замороженный снимок `db/schema_0001.sql` (локально —
  `../../db/schema_0001.sql`, в образе backend — `/app/db/schema_0001.sql`), создаёт 16
  таблиц, индексы и комментарии, затем выдаёт права роли `LIBRARY_APP_USER` (по умолчанию
  `library_app`), если она существует. Имя роли проверяется регулярным выражением.
- `0002_circulation` читает `db/sql/0002_circulation.sql`: добавляет `loans.renewed_count` и
  `readers.block_reason` с сохранением данных, PL/pgSQL-функции, триггеры аудита и индексы.
- `0003_analytics` читает `db/sql/0003_analytics.sql`: 22 индекса, 4 view, 2 MV и
  `SECURITY DEFINER` функции `refresh_analytics`, `get_audit_log`, `count_audit_log`,
  `set_account_password`; выдаёт `SELECT`/`EXECUTE`/табличные права роли приложения.
- Запуск: `cd backend && uv run alembic upgrade head`; в Compose — сервис `migrate`.
  Проверено на временной БД: `upgrade head` → `downgrade -1` → `upgrade head` (объекты и
  права `0003` при downgrade удаляются, права `0002` сохраняются).
- **Правило:** не изменяйте семантику уже применённых миграций `0001`–`0003`. Новые ревизии
  добавляйте с согласованными `revision`/`down_revision`, включайте в них `GRANT`/`EXECUTE`
  для новых объектов и синхронно обновляйте `db/schema.sql` и `db/er.dbml`. Миграции с
  изменением существующих данных должны быть data-preserving и проверяться на копии БД.

## Генератор данных и пакетный загрузчик

Оба скрипта читают корневой `.env` (`load_dotenv`, без перезаписи уже заданных переменных) и
требуют DSN владельца схемы: `--dsn` или `MIGRATION_DATABASE_URL` (fallback —
`DATABASE_URL`). При запуске из `backend/` или контейнера `migrate`:

### Генератор `scripts.generate_data`

```bash
cd backend
uv run python -m scripts.generate_data --profile demo --reset
uv run python -m scripts.generate_data --profile perf --reset --seed 42
```

Параметры:

- `--profile demo|perf` — профиль объёма (по умолчанию `demo`);
- `--scale` — множитель объёма (например, `0.1` для быстрой проверки);
- `--seed` — зерно генератора (по умолчанию `42`);
- `--reset` — очистить таблицы перед генерацией (без него при непустой БД скрипт
  останавливается с подсказкой);
- `--demo-password` — пароль демо-учётных записей (по умолчанию `DEMO_PASSWORD` или
  `demo12345`).

Генератор пишет через `COPY` с явными ID и сбросом последовательностей, создаёт согласованные
состояния выдач, возвратов, броней, штрафов и экземпляров (включая `written_off`, `lost`,
просрочки, активные и закрытые брони). Профиль `perf` создаёт 457 022 записи в основных
таблицах; полный прогон на локальной машине занял около 3 минут 39 секунд. Нагрузочные
данные следует хранить в отдельной БД (например, `library_perf`), не смешивая с `demo`.
После массовой загрузки обновите MV командой `scripts.refresh_analytics` (см. ниже).

### Загрузчик `scripts.load_batch`

```bash
cd backend
uv run python -m scripts.load_batch --entity books --file ../docs/examples/books.csv
uv run python -m scripts.load_batch --entity copies --file ../docs/examples/copies.csv
```

В Docker Compose:

```bash
docker compose run --rm migrate python -m scripts.load_batch \
  --entity books --file /app/docs/examples/books.csv
docker compose run --rm migrate python -m scripts.load_batch \
  --entity copies --file /app/docs/examples/copies.csv
```

Параметры: `--entity books|copies` (обязательно), `--file` (обязательно), `--dsn`,
`--encoding utf-8-sig`, `--batch-size 500` (валидные строки фиксируются пачками).

Валидация и обработка ошибок:

- корректные строки вставляются; отклонённые не прерывают загрузку и записываются в
  `load_errors` с общим `batch_id`, `source_file`, `row_number` (номер строки CSV, где
  заголовок — строка 1), `entity_type` (`book`/`copy`), `raw_data` (`jsonb`) и
  `error_message`;
- в конце печатается сводка (`batch_id`, всего/загружено/отклонено, первые 5 ошибок) и
  готовый SQL для просмотра всех ошибок:
  `SELECT row_number, raw_data, error_message FROM load_errors WHERE batch_id = '...' ORDER BY row_number;`;
- ошибки структуры файла (нет обязательных колонок, пустой файл) завершают работу с кодом 2,
  ошибки подключения/БД — с кодом 1.

Формат `books.csv`:

- обязательные колонки: `title`, `publication_year`, `publisher_name`, `category_name`,
  `authors`;
- необязательные: `subtitle`, `isbn`, `language_code` (по умолчанию `ru`), `pages`,
  `description`;
- издательство, категория и авторы ищутся в справочниках без учёта регистра и должны
  существовать; для неоднозначного ФИО (несколько совпадений) строка отклоняется;
- `authors` — авторы через `;` в формате `Фамилия Имя [Отчество]` (порядок сохраняется как
  `author_order`, не более 20 авторов, повторы запрещены);
- проверяются ISBN (формат и уникальность в БД и внутри файла), год 1400–2100, страницы
  1–20000, `language_code` `^[a-z]{2,3}$`, длины полей.

Формат `copies.csv`:

- обязательные колонки: `book_id`, `inventory_number`, `barcode`;
- необязательные: `shelf_location`, `copy_condition` (`new`/`good`/`worn`/`damaged`, по
  умолчанию `good`), `acquired_at` (`YYYY-MM-DD`, по умолчанию текущая дата),
  `replacement_price` (неотрицательное число, до 2 знаков после запятой, по умолчанию 0);
- проверяются существование `book_id`, уникальность `inventory_number` и `barcode` в БД и
  внутри файла, длины полей; новые экземпляры всегда получают статус `available`.

Примеры `docs/examples/books.csv` (3 валидные строки + 1 отклоняемая) и `copies.csv`
(3 валидные + 2 отклоняемые) рассчитаны на справочники и книги `book_id` 1–2 из
демо-профиля (издательства «Эксмо», «АСТ», «Азбука-Аттикус», категории «Современная проза»,
«Детективы», соответствующие авторы).

### Обновление аналитики `scripts.refresh_analytics`

```bash
cd backend
uv run python -m scripts.refresh_analytics
# или явно DSN владельца схемы:
uv run python -m scripts.refresh_analytics \
  --dsn postgresql://library_owner:...@localhost:5432/library_dev
```

В Docker Compose:

```bash
docker compose run --rm migrate python -m scripts.refresh_analytics
```

Скрипт требует DSN владельца (`--dsn`, иначе `MIGRATION_DATABASE_URL`/`DATABASE_URL`),
работает в `autocommit` и выполняет `REFRESH MATERIALIZED VIEW CONCURRENTLY` для
`mv_popular_books` и `mv_library_monthly_stats` (обоим нужен уникальный индекс; читатели не
блокируются). Он печатает число строк и время обновления каждого MV. То же обновление из
API доступно администратору: `POST /api/v1/reports/refresh` вызывает
`SECURITY DEFINER` функцию `refresh_analytics()`.

## Тесты и линтеры

Backend-тесты — интеграционные: работают с реальным PostgreSQL, пересоздают тестовую БД
один раз за сессию (`DROP DATABASE ... WITH (FORCE)`, `CREATE DATABASE`, `alembic upgrade
head`) и очищают все 16 таблиц через `TRUNCATE ... RESTART IDENTITY CASCADE` между тестами
(после очистки `conftest` также обновляет оба MV, чтобы отчёты видели актуальные данные).

Перед запуском должны существовать роль `library_app` (для `TEST_DATABASE_URL`) и учётная
запись из `TEST_MIGRATION_URL` с правом `CREATEDB` (например, `postgres` или
`library_owner` с `CREATEDB`) — саму тестовую БД можно не создавать заранее, тесты
пересоздадут её сами. Задайте переменные окружения:

```bash
cd backend
uv sync

# bash / Git Bash
export TEST_MIGRATION_URL="postgresql+psycopg://library_owner:owner-password@localhost:5432/library_test"
export TEST_DATABASE_URL="postgresql+psycopg://library_app:app-password@localhost:5432/library_test"
uv run pytest -q
```

```powershell
# PowerShell
$env:TEST_MIGRATION_URL="postgresql+psycopg://library_owner:owner-password@localhost:5432/library_test"
$env:TEST_DATABASE_URL="postgresql+psycopg://library_app:app-password@localhost:5432/library_test"
uv run pytest -q
```

> **Осторожно:** база из `TEST_MIGRATION_URL` пересоздаётся и очищается. Никогда не
> указывайте там `library`/`library_dev`/`library_perf` — только отдельную тестовую БД.
> Тесты сами выставляют `DB_DISABLE_POOL=true` и тестовый `JWT_SECRET`, а на Windows —
> `WindowsSelectorEventLoopPolicy`. Роль `library_app` должна иметь `CONNECT` к тестовой БД
> (её создаёт `01-create-app-role.sh` или `GRANT CONNECT` вручную).

Покрытие (52 теста):

- `test_health_auth.py` — `/health`, вход/`/auth/me`, регистронезависимый логин, неверный
  пароль/неактивная запись, защита маршрутов и ролей, конверт ошибок валидации;
- `test_schema_constraints.py` — Alembic и 16 таблиц, ограничения справочников, каскады и
  `RESTRICT`, частичные уникальные индексы, 1:0..1 `loans`/`loan_returns`, состояния броней
  и штрафов, инварианты `user_accounts`, минимальные права `library_app` (в т. ч. запрет
  `UPDATE(password_hash)` и отсутствие доступа к `audit_log`/`load_errors`);
- `test_catalog_api.py` — полный CRUD каталога и фонда, фильтры/сортировка/пагинация,
  кириллический поиск в нижнем регистре, конфликты и ошибки ссылочной целостности;
- `test_circulation.py` — выдача/возврат/просрочка/штраф/оплата, отказы `LB001`–`LB012`,
  очередь броней, повреждение/утрата, аудит и права, конкурентная выдача, API обслуживания;
- `test_analytics.py` — наличие view, MV, индексов и функций; корректность данных
  представлений; `REFRESH` обновляет MV; `SELECT`/`EXECUTE` и `SECURITY DEFINER`-хелперы;
- `test_admin_api.py` — admin-only доступ, CRUD сотрудников, жизненный цикл учётных записей,
  сброс/смена пароля, защита собственной записи, фильтры/пагинация аудита;
- `test_cabinet_api.py` — доступ только reader, изоляция чужих данных, профиль, бронь/отмена,
  запрет отмены чужой брони, свои выдачи/штрафы;
- `test_reports_api.py` — доступ staff/admin, пустая БД, сводка/фонд/просрочки/должники/
  авторы, фильтры и сортировка `mv_popular_books`, помесячная динамика, эффективность броней,
  обновление MV только admin;
- `test_scripts.py` — загрузчик книг и экземпляров (валидация, `load_errors`, батчи,
  дедупликация), демо-профиль генератора (инварианты и вход), план объёмов perf-профиля.

Линтеры и форматирование:

```bash
uv run ruff format --check app alembic scripts tests run_dev.py
uv run ruff check app alembic scripts tests run_dev.py
```

CI: `.github/workflows/ci.yml` (GitHub Actions) на push/pull request поднимает сервис
`postgres:18` с ICU, создаёт роль `library_app` шагом `psql` (init-скрипт контейнера
выполняется только при первом старте), применяет `alembic upgrade head`, затем запускает
`ruff format --check`, `ruff check` и `pytest -q`. Пароли/секреты в workflow — фиктивные
переменные окружения CI; `.env` в репозиторий не коммитится.

## Веб-интерфейс Streamlit

Файлы UI плоские (`ui/app.py`, `ui/api_client.py`, `ui/ui_helpers.py`, `ui/page_*.py`) —
без пакета `views/`, чтобы пути `st.Page(...)` были простыми. Все запросы идут через
`api_client.py` (HTTP, таймаут 15 с, Bearer-токен из `st.session_state`, ошибки API
преобразуются в `ApiError` и показываются пользователю с кодом и деталями).

- **Вход (`app.py`)** — форма логина/пароля, подсказка с демо-учётными записями; после входа
  — боковая панель с логином, ролью, кнопкой «Выйти» и формой «Сменить пароль»
  (`POST /api/v1/auth/password`). Навигация через `st.navigation` и зависит от роли
  (`is_reader`/`is_staff`/`is_admin` в `ui_helpers.py`): читатель видит «Каталог книг» и
  «Личный кабинет», `librarian`/`admin` — каталог, фонд, обслуживание, читателей и отчёты,
  `admin` дополнительно — «Администрирование».
- **Каталог книг (`page_catalog.py`)** — доступен всем авторизованным пользователям.
  Поиск (`q`), фильтры по издательству, категории, автору, диапазону годов и наличию
  свободных экземпляров, сортировка и порядок, размер страницы (12/6/24/48), сброс фильтров,
  пагинация, карточки книг с авторами, издательством, категорией, ISBN, числом страниц и
  доступностью экземпляров.
- **Управление фондом (`page_fund.py`)** — только для ролей `librarian`/`admin` (для
  читателя пункт меню скрыт, а при прямом запуске выводится сообщение и `st.stop()`).
  Вкладки: «Книги» (добавление с выбором авторов в нужном порядке, поиск, редактирование,
  удаление), «Экземпляры» (добавление к выбранной книге, фильтры по статусу/состоянию,
  поиск, редактирование учётных данных, удаление доступного экземпляра), «Издательства»,
  «Категории», «Авторы» (поиск, добавление, редактирование, удаление с подтверждением).
- **Обслуживание и читатели (`page_service.py`, `page_readers.py`)** — только staff:
  выдача/возврат/утрата, брони, штрафы, поиск и карточка читателя (см. срез P2).
- **Личный кабинет (`page_cabinet.py`)** — только reader: профиль и показатели, вкладки
  «Мои выдачи» (фильтр по статусу, просрочки, штрафы), «Мои брони» (создание по `book_id`,
  список, отмена активной брони) и «Мои штрафы».
- **Отчёты и аналитика (`page_reports.py`)** — staff/admin: сводка, фонд по категориям,
  популярные книги по MV с поиском/сортировкой/пагинацией, популярные авторы, просроченные
  выдачи, должники, помесячная динамика (таблица и линейный график), эффективность броней;
  кнопка «Обновить MV» доступна только `admin`.
- **Администрирование (`page_admin.py`)** — только admin: сотрудники (создание, поиск,
  фильтр по увольнению, редактирование, удаление), учётные записи (создание, фильтры,
  блокировка, сброс пароля) и журнал аудита с фильтрами по сущности/операции/датам/пользователю
  и просмотром `old_data`/`new_data`.

Статус экземпляра в UI только отображается — он меняется процедурами P2. UI проверен
локально headless-сценариями `streamlit.testing.v1.AppTest` против запущенного API для ролей
reader, staff и admin (вход/выход, ролевая навигация, каталог, фонд, кабинет, отчёты,
администрирование, смена пароля, отображение ошибок API). Автоматические UI-тесты в
репозиторий пока не добавлены — см. `TODO.md`.

## Docker и инфраструктура

- `backend/Dockerfile` — образ на `python:3.12-slim` с `uv`: ставит зависимости по
  `uv.lock` (`uv sync --frozen --no-dev`) в `/opt/venv`, копирует `backend/`,
  `db/schema_0001.sql` (нужен миграции `0001`) и `db/sql/` (SQL миграций `0002`–`0003`) в
  `/app/db/`. Используется и для `api`, и для одноразового `migrate`.
- `ui/Dockerfile` — `python:3.12-slim`, установка `ui/requirements.txt`, запуск Streamlit на
  `0.0.0.0:8501` в headless-режиме.
- `docker-compose.yml`:
  - `db` — `postgres:18-alpine`, healthcheck `pg_isready`, volume
    `postgres_data:/var/lib/postgresql` (в PostgreSQL 18 официальный образ хранит данные
    внутри `/var/lib/postgresql`), init-скрипт
    `./db/postgres/init:/docker-entrypoint-initdb.d:ro`;
  - `migrate` — собирается из `backend/Dockerfile`, запускает `alembic upgrade head`,
    получает `MIGRATION_DATABASE_URL`, `LIBRARY_APP_USER`, `DEMO_PASSWORD`, монтирует
    `./docs:/app/docs:ro` для примеров CSV; через него же удобно запускать генератор,
    загрузчик и `scripts.refresh_analytics`;
  - `api` — зависит от `db` (healthy) и `migrate` (completed successfully), healthcheck через
    `urllib.request` на `/health`, публикует `${API_PORT:-8000}:8000`;
  - `ui` — зависит от `api` (healthy), получает `API_BASE_URL=http://api:8000`, публикует
    `${UI_PORT:-8501}:8501`.
- `.dockerignore` исключает `.git`, `.env*` (кроме `.env.example`), виртуальные окружения,
  кэши, логи, `ui/`, `docs/`, `db/postgres/`, `db/er.dbml`, `data/`.
- `.github/workflows/ci.yml` — CI-пайплайн backend (PostgreSQL 18, роль `library_app`,
  Alembic, ruff, pytest).
- `.env.example` содержит все переменные с пояснениями; секреты в репозиторий не
  коммитятся.

## Соглашения разработки и зоны ответственности

### Участник 1 (готово)

Данные и каталог, инфраструктура: `db/schema.sql`, `db/er.dbml`, init-скрипт роли, Alembic
и миграция `0001`, ядро backend (конфиг, БД, ошибки, JWT/пароли, health), ORM и API
каталога/фонда, генератор и загрузчик, Streamlit-каталог и управление фондом, Docker
Compose/Dockerfile, тесты, README/TODO.

### Участник 2 (готово)

Циркуляция, БД-логика и транзакции: миграция `0002_circulation` с сохранением данных,
PL/pgSQL-функции/триггеры, аудит шести сущностей, поддержание `book_copies.status`, коды
`LB001`–`LB012`/`P0002`, атомарные многотабличные операции, сценарий аномалии параллелизма
и его предотвращение (`docs/concurrency.md`), права на новые объекты, API/UI обслуживания
(читатели, выдачи, возвраты, брони, штрафы) и тесты.

### Участник 3 (готово)

Аналитика, производительность, аутентификация и качество: миграция `0003_analytics` (22
индекса, 4 view, 2 MV, `SECURITY DEFINER` функции), 12 аналитических SQL-запросов,
`EXPLAIN (ANALYZE, BUFFERS)` до/после на perf-БД (`docs/performance.md`), администрирование
и аудит-API, смена собственного пароля, отчётные API, читательский кабинет, Streamlit-страницы
кабинета/отчётов/админки с ролевой навигацией, CI и финальная ревизия прав/документации.

### Технические соглашения

- Backend: Python-код в `backend/app` — асинхронный SQLAlchemy 2; Pydantic-схемы входа
  наследуются от `InputModel` (обрезка пробелов), выхода — от `ReadModel`; списки
  возвращают `Page[T]` через `build_page`; ошибки — только через `ApiError` с кодами из
  `app/core/errors.py`; ограничения целостности дублируются в БД.
- Поиск по подстроке — через `like_pattern()` + `ilike_ci()`; не используйте «сырой»
  `ILIKE` без ICU-коллации, иначе кириллица в C-локали сломается.
- Новые таблицы/функции/права — только новой миграцией Alembic с `GRANT`/`EXECUTE` для
  роли приложения; синхронно обновляйте `db/schema.sql`, `db/er.dbml`, тесты и README.
- Секреты — только в `.env`/переменных окружения; `.env` в git не попадает.
- Стиль Python: `ruff format` и `ruff check` (line-length 110, правила E/F/I/UP/B/SIM,
  `target-version = py312`); именование файлов/переменных — `snake_case`, классов —
  `PascalCase`.
- UI: только HTTP-вызовы API через `api_client.py`, без импорта SQLAlchemy/psycopg;
  проверка роли перед показом страницы; сообщения об ошибках — через `show_api_error` /
  `format_api_error`.
- Git: осмысленные коммиты; не коммитить `.env`, `*.csv` вне `docs/examples` и
  `tests/fixtures`, `.venv`, кэши. При параллельной работе над миграциями согласуйте
  `revision`/`down_revision`, чтобы не получить несколько heads Alembic.

## Статус проверки и известные ограничения

Проверено локально:

- backend: `52 passed` (pytest, PostgreSQL 18.6), `ruff format --check` и `ruff check` без
  замечаний;
- миграции `0001`–`0003` накатываются на чистую БД; на временной БД проверен цикл
  `upgrade head` → `downgrade -1` → `upgrade head` (объекты/права `0003` удаляются и
  создаются заново, права `0002` сохраняются); init-скрипт проверен на локальном PostgreSQL;
- генератор: полный профиль `demo` (3698 записей) и полный профиль `perf` (457 022 записи,
  ~3 мин 39 с) на локальном PostgreSQL;
- загрузчик: примеры `books.csv` (3 загружено / 1 отклонена) и `copies.csv`
  (3 загружено / 2 отклонены), ошибки в `load_errors`;
- аналитика: все 12 запросов `db/queries/` выполнены на demo-, perf-БД и пустой БД без
  ошибок; результаты и контрольные значения — в `docs/analytics.md`;
- индексы: на perf-БД сняты `EXPLAIN (ANALYZE, BUFFERS)` до/после `0003` (например, Q3
  153 → 3,2 мс, Q6 158 → 0,33 мс, Q1 211 → 47 мс); сводка и ограничения методики — в
  `docs/performance.md`; `refresh_analytics` на perf обновляет MV за ~1,06 с и ~0,76 с;
- права: роль `library_app` не имеет DDL, владения, доступа к `audit_log`/`load_errors` и
  прямого `UPDATE(password_hash)`; новые права выданы только на view/MV/функции и
  разрешённые колонки/таблицы (проверено тестами и SQL-ревизией);
- API запущен локально (`run_dev.py`), `/health`, `/auth/login`, каталог, CRUD, отчёты,
  кабинет и администрирование проверены;
- UI проверен через `streamlit.testing.v1.AppTest` (Streamlit 1.68, Python 3.12) против
  локального API — сценарии входа, ролей reader/staff/admin, каталога, фонда, кабинета,
  отчётов, администрирования и смены пароля проходят без исключений;
- Docker Compose end-to-end (Docker Engine 28.1.1, Compose v2.35.1, хост-порт БД 5433 из-за
  локальной PostgreSQL на 5432): `up -d --build`, `db` healthy, `migrate` выполнил
  `0001`–`0003`, `api` healthy (`/health` → `{"status":"ok","database":"ok"}`), `ui` отвечает;
  demo-данные сгенерированы через `migrate` (3698 записей), MV обновлены (250 и 7 строк);
  smoke API (`/auth/login` для admin и reader, `/reports/*`, `/admin/*`, `/cabinet/*`, `/books`)
  и вход в UI (`http://localhost:8501`, страница отчётов) прошли без ошибок;
- `docker compose --env-file .env.example config` завершается успешно и выдаёт валидную
  конфигурацию.

Известные ограничения:

- Автоматические UI-сценарии `AppTest` не перенесены в репозиторий; в репозитории только
  временные smoke-сценарии AppTest и ручная Docker-проверка UI.
- Материализованные представления показывают состояние на момент последнего `REFRESH`;
  после массовых изменений данных запускайте `scripts.refresh_analytics` или
  `POST /api/v1/reports/refresh` (admin).
- На perf-БД `audit_log` пуст, поэтому индексы аудита не измерялись на объёме (только
  корректность API/прав тестами); они рассчитаны на рост журнала при эксплуатации.
- `ilike_ci` требует PostgreSQL с ICU (официальные сборки и Docker-образы его содержат).
  `pg_trgm` для поиска не подключался: на 12 тыс. книг `ILIKE` с ICU-коллацией дешевле, а
  эффект триграмм требует отдельного замера.
- Профиль `perf` не следует запускать в одну БД с `demo`.

## Документация

- [`TODO.md`](TODO.md) — план/статус срезов и матрица соответствия требованиям ТЗ.
- [`docs/analytics.md`](docs/analytics.md) — view/MV, 12 аналитических запросов и результаты
  на demo/perf/пустой БД.
- [`docs/performance.md`](docs/performance.md) — индексы, `EXPLAIN (ANALYZE, BUFFERS)` до/после
  и ограничения методики.
- [`docs/concurrency.md`](docs/concurrency.md) — сценарий аномалии параллелизма и защиты (P2).
- `docs/Техническое_задание_итоговый_курсовой_проект.pdf` — техническое задание.
- `db/schema.sql`, `db/er.dbml` — схема и ER-диаграмма; `db/sql/` — SQL миграций `0002`–`0003`.
- `db/queries/` — аналитические SQL-запросы; `db/perf/explain_queries.sql` — замеры EXPLAIN.
- `docs/examples/books.csv`, `docs/examples/copies.csv` — примеры для загрузчика.
- `.github/workflows/ci.yml` — CI-пайплайн.
- Swagger UI запущенного API: <http://localhost:8000/docs>.

## Обслуживание читателей (участник 2)

Миграция `0002_circulation` добавляет `loans.renewed_count` и `readers.block_reason` с сохранением
данных. SQL функций и триггеров: `db/sql/0002_circulation.sql`. Миграция `0001` теперь читает
замороженный снимок `db/schema_0001.sql`; актуальная схема — `db/schema.sql` и `db/sql/`.

Функции: `issue_loan`, `return_loan`, `mark_loan_lost`, `renew_loan`, `reserve_book`,
`cancel_reservation`, `mark_reservation_ready`, `expire_reservations`, `write_off_copy`,
`pay_fine`, `waive_fine`, `archive_reader`.

Правила:

- Штраф за просрочку: календарные дни (UTC) после `due_at` × `daily_fine` категории.
- Готовая бронь хранится 3 дня; очередь обслуживается по времени создания.
- Продление: не более 2 раз, без просрочки и без очереди на книгу.
- Повреждённый экземпляр списывается; сумму ущерба задаёт библиотекарь.
- Утрата: штраф на `replacement_price` плюс просрочка.

Аудит: триггеры на `books`, `book_copies`, `readers`, `loans`, `reservations`, `fines` пишут в
`audit_log`. API передаёт автора через `app.user_id`. Генератор отключает аудит на время загрузки
(`app.skip_audit`, действует только для владельца таблиц).

Права: приложение получает `EXECUTE` на бизнес-функции и `INSERT/UPDATE` на `readers`.
Прямой записи в таблицы обслуживания и доступа к `audit_log` нет.

API (только `librarian`/`admin`, префикс `/api/v1`):

- `/reader-categories`, `/readers`, `/readers/{id}`
- `/loans`, `/loans/{id}`, `/loans/{id}/return|renew|lost`, `/copies/{id}/write-off`
- `/reservations`, `/reservations/expire`, `/reservations/{id}/cancel|ready|issue`
- `/fines`, `/fines/{id}/pay|waive`

Коды ошибок: `LB001`–`LB012` (см. выше), `P0002` объект не найден (404).
Сценарий конкурентности: `docs/concurrency.md`.

## Аналитика, отчёты и администрирование (участник 3)

### Миграция `0003_analytics`

Канонический SQL — `db/sql/0003_analytics.sql`; миграция применяется после `0002_circulation`,
обновляет `db/schema.sql` и `db/er.dbml`, имеет рабочий `downgrade` (снимает выданные права и
удаляет объекты `0003`). Содержит:

- **22 индекса** под аналитику, отчёты и типовые фильтры API, включая частичные
  `loans_status_due_idx` (`WHERE status = 'active'`) и `loans_reader_history_idx`
  `(reader_id, issued_at DESC)`, а также индексы `audit_log` под фильтры админ-API;
  уникальные индексы `mv_popular_books_book_uq` и `mv_library_monthly_stats_month_uq` обязательны
  для `REFRESH MATERIALIZED VIEW CONCURRENTLY`;
- **4 обычных представления** без `password_hash` и чувствительных полей:
  `v_book_availability` (книга, авторы, издательство, категория, экземпляры по статусам),
  `v_active_loan_details` (активные выдачи, просрочка в календарных днях UTC),
  `v_reader_debts` (активные/просроченные выдачи, сумма неоплаченных штрафов, превышение
  `max_unpaid_fine`), `v_reservation_queue` (позиция `waiting`-брони и время ожидания);
- **2 материализованных представления**: `mv_popular_books` (рейтинг книг по выдачам всего,
  за 90 дней до refresh, последняя выдача, активные выдачи) и `mv_library_monthly_stats`
  (помесячно по UTC: выдано, возвращено, утрачено, начислено/закрыто штрафов);
- **`SECURITY DEFINER` функции** с `SET search_path = public, pg_temp`: `refresh_analytics()`,
  `get_audit_log(...)`, `count_audit_log(...)`, `set_account_password(bigint, text)`.

Права `library_app` после миграций `0001`–`0003`: `SELECT` на все 4 view и 2 MV; `EXECUTE` на
4 функции `0003` и 12 бизнес-функций `0002`; `INSERT/UPDATE/DELETE` на `employees`; колоночные
`INSERT (login, password_hash, role, reader_id, employee_id, is_active, last_login_at)` и
`UPDATE (login, role, reader_id, employee_id, is_active)` на `user_accounts`. Прямого доступа к
`audit_log`/`load_errors`, владения MV и `UPDATE(password_hash)` у приложения нет: хеш Argon2
записывается только через `set_account_password`, аудит читается через `get_audit_log`.

### Обновление MV

- CLI владельца схемы (autocommit, `REFRESH MATERIALIZED VIEW CONCURRENTLY`):

  ```bash
  cd backend
  uv run python -m scripts.refresh_analytics
  docker compose run --rm migrate python -m scripts.refresh_analytics   # в Compose
  ```

  DSN — `--dsn`, иначе `MIGRATION_DATABASE_URL`, иначе `DATABASE_URL`.

- API администратора: `POST /api/v1/reports/refresh` вызывает `refresh_analytics()` и
  возвращает `refreshed_at`; остальным ролям — `403 forbidden`.
- `CONCURRENTLY` не блокирует читателей, требует уникального индекса на каждом MV; после
  `TRUNCATE`/массовой загрузки MV нужно обновить повторно (тестовый `conftest` делает это
  автоматически после очистки таблиц).

### SQL-запросы и результаты

В `db/queries/` — 12 нумерованных аналитических запросов с комментариями: топ книг, фонд по
категориям, просроченные выдачи, должники, помесячная динамика, эффективность броней, авторы и
издательства (без двойного счёта M:N), загруженность сотрудников, категории читателей/долги,
неактивные читатели, списания/утраты по категориям. Каталог, использованные таблицы/оконные
функции, примеры и контрольные значения на demo- (3698 записей), perf- (457 022 записи) и
пустой БД — в [`docs/analytics.md`](docs/analytics.md).

Замеры производительности: `db/perf/explain_queries.sql` и
[`docs/performance.md`](docs/performance.md) — `EXPLAIN (ANALYZE, BUFFERS)` до/после `0003`
на `library_perf` (PostgreSQL 18.6, ~141 МБ). Ключевые эффекты: Q3 (просроченные выдачи,
частичный индекс) 153 → 3,2 мс, Q6 (история выдач читателя) 158 → 0,33 мс, Q1 (топ книг за
7 дней) 211 → 47 мс, Q5 (брони книги) 5,1 → 0,35 мс; агрегат по всему фонду (Q2) ожидаемо
остаётся Seq Scan. Ограничения методики (прогретый кэш, локальный диск, пустой `audit_log` в
perf) зафиксированы в отчёте.

### Аутентификация, администрирование и аудит

- `POST /api/v1/auth/password` — смена собственного пароля с проверкой текущего
  (`400 invalid_current_password`), Argon2-хешированием и записью через `set_account_password`.
- Admin-only (`/api/v1/admin/*`, иначе `403 forbidden`):
  - сотрудники: `GET/POST /employees`, `GET/PATCH/DELETE /employees/{id}` (поиск, фильтр
    `dismissed`, сортировка, пагинация, проверка дат приёма/увольнения);
  - учётные записи: `GET/POST /accounts`, `GET/PATCH /accounts/{id}` (роль и привязка к
    `reader_id`/`employee_id` по `user_accounts_role_link_chk`, уникальность логина без учёта
    регистра, `is_active`; нельзя отключить себя или изменить собственную роль —
    `cannot_deactivate_self`/`cannot_change_own_role`), сброс пароля
    `POST /accounts/{id}/reset-password`. `password_hash` никогда не возвращается в API;
  - аудит: `GET /admin/audit` с фильтрами `entity_name`, `entity_id`, `operation`
    (`INSERT`/`UPDATE`/`DELETE`), `changed_from`/`changed_to`, `app_user_id` и пагинацией;
    читает `audit_log` только через `SECURITY DEFINER` функции.
- Отчётные API (`/api/v1/reports/*`, staff/admin): `summary`, `fund`, `popular-books`
  (`mv_popular_books`, поиск/фильтр по категории/сортировка/пагинация), `popular-authors`
  (`days`, `limit`), `overdue`, `debtors` (`v_reader_debts`), `monthly`
  (`mv_library_monthly_stats`), `reservations`; обновление MV — только admin.
- Читательский кабинет (`/api/v1/cabinet/*`, только reader): `profile` (категория, лимиты,
  активные/просроченные выдачи, долг), `loans` (`status`, `overdue`), `reservations`
  (список/создание через `reserve_book`/отмена своей брони), `fines` (`status`). Все выборки
  ограничены `reader_id` текущего пользователя, чужие данные недоступны (404/403).

### UI и тесты

- Страницы `ui/page_cabinet.py` (reader), `ui/page_reports.py` (staff/admin с кнопкой refresh
  для admin) и `ui/page_admin.py` (admin) подключены в `ui/app.py` через ролевую навигацию;
  смена пароля — в сайдбаре. Проверены headless `AppTest`-сценариями для reader/staff/admin.
- Тесты P3: `backend/tests/test_analytics.py`, `test_admin_api.py`, `test_cabinet_api.py`,
  `test_reports_api.py`; всего в проекте 52 теста. CI — `.github/workflows/ci.yml`.
