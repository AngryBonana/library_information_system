# Информационная система библиотеки

Курсовой проект по дисциплине «Информационные системы»: единая библиотека (без филиалов) с
электронным каталогом, учётом физического фонда, обслуживанием читателей, бронированием,
штрафами и аналитикой.

Проект разделён между тремя участниками. В репозитории уже реализован **срез участника 1**:
схема БД, генератор и пакетный загрузчик данных, REST API каталога и фонда, Streamlit-интерфейс
каталога и управления фондом, инфраструктура Docker Compose и автоматические тесты.
Задачи участников 2 и 3 (циркуляция, PL/pgSQL, транзакции, аналитика, производительность,
развитие аутентификации и интерфейса) перечислены в [`TODO.md`](TODO.md).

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

2. Соберите и запустите сервисы:

   ```bash
   docker compose up -d --build
   ```

   Что происходит при первом запуске:

   - `db` (`postgres:18-alpine`) инициализирует кластер и выполняет
     `db/postgres/init/01-create-app-role.sh` — создаёт роль `library_app` без прав владельца
     (`LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE`) и выдаёт `CONNECT` на БД;
   - `migrate` один раз выполняет `alembic upgrade head` (миграция `0001_initial_schema`):
     создаёт таблицы по `db/schema.sql` и выдаёт права роли `library_app`;
   - `api` стартует после успешной миграции и отвечает на `/health`;
   - `ui` стартует после healthcheck API.

3. Заполните БД демонстрационными данными (через сервис `migrate`, у которого есть DSN
   владельца схемы):

   ```bash
   docker compose run --rm migrate python -m scripts.generate_data --profile demo --reset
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
(`alembic/env.py`) и скрипты (`scripts/generate_data.py`, `scripts/load_batch.py`). Явно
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

Профиль `demo` создаёт **3696 записей** в основных таблицах (20 издательств, 12 категорий,
60 авторов, 250 книг, экземпляры, 250 читателей, 8 сотрудников, выдачи, брони, штрафы).
Профиль `perf` создаёт **456 686 записей** в основных таблицах (12 000 книг, 41 895
экземпляров, 220 000 исторических выдач с возвратами, 20 000 активных выдач, 25 000 броней,
99 203 штрафа и др.) и предназначен для **отдельной** БД нагрузочного тестирования.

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
├── docker-compose.yml            # db, migrate, api, ui
├── README.md
├── TODO.md                       # задачи участников 2 и 3, статус участника 1
├── db/
│   ├── schema.sql                # канонический DDL (16 таблиц) для ER-сайтов и M1
│   ├── er.dbml                   # ER-диаграмма для dbdiagram.io / dbdocs.io
│   └── postgres/init/
│       └── 01-create-app-role.sh # создание роли library_app при инициализации БД
├── docs/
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
│   │   └── versions/0001_initial_schema.py
│   ├── app/
│   │   ├── main.py               # FastAPI, OpenAPI, подключение роутеров
│   │   ├── core/                 # конфиг, безопасность, пароли, ошибки, обработчики
│   │   ├── db/                   # Base, асинхронный engine/session
│   │   ├── models/               # ORM: каталог и UserAccount
│   │   ├── schemas/              # Pydantic-схемы, Page, InputModel/ReadModel
│   │   ├── services/catalog.py   # like_pattern, ilike_ci, get_or_404 и др.
│   │   └── api/
│   │       ├── deps.py           # JWT, текущий пользователь, StaffUser
│   │       └── routes/           # health, auth, publishers, authors, categories,
│   │                             # books, copies
│   ├── scripts/
│   │   ├── generate_data.py      # генератор demo/perf
│   │   └── load_batch.py         # пакетная загрузка CSV (books/copies) + load_errors
│   └── tests/                    # 25 интеграционных тестов на реальном PostgreSQL
└── ui/
    ├── Dockerfile
    ├── requirements.txt
    ├── app.py                    # вход, ролевая навигация, выход
    ├── api_client.py             # HTTP-клиент к FastAPI, ApiError
    ├── ui_helpers.py             # словари статусов, форматирование ошибок, flash
    ├── page_catalog.py           # каталог: поиск, фильтры, сортировка, пагинация
    └── page_fund.py              # управление фондом (роли librarian/admin)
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

### Роли и права доступа

| Роль | Назначение | Права |
|---|---|---|
| `library_owner` (`POSTGRES_USER`) | Владелец схемы | DDL, миграции, генерация данных, загрузка CSV, обслуживание. |
| `library_app` (`LIBRARY_APP_USER`) | Роль API и UI-запросов | Только права, выданные миграцией `0001`: `USAGE` на `public`; `SELECT/INSERT/UPDATE/DELETE` на `publishers`, `authors`, `categories`, `books`, `book_authors`, `book_copies`; `SELECT` на таблицы обслуживания (`readers`, `reader_categories`, `employees`, `loans`, `loan_returns`, `reservations`, `fines`) и `user_accounts`; `UPDATE (last_login_at)` на `user_accounts`; `USAGE/SELECT` на последовательности. Нет прав на `audit_log`, `load_errors`, DDL и владение объектами. |

Роль приложения создаётся скриптом `db/postgres/init/01-create-app-role.sh` (Compose) или
вручную; миграция `0001` выдаёт права, если роль существует. Новые таблицы, представления,
функции и процедуры участники 2 и 3 добавляют **вместе с явными `GRANT`/`EXECUTE`** в своих
миграциях. Генератор и загрузчик требуют DSN владельца (`MIGRATION_DATABASE_URL`), так как
пишут в служебные таблицы и таблицы обслуживания.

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
- Роли: `reader`, `librarian`, `admin`. Чтение каталога публично, изменение каталога и
  фонда — только `librarian`/`admin` (зависимость `StaffUser`, иначе `403 forbidden`).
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
| `40001` | 409 | `serialization_failure` | Конфликт сериализации транзакций. |
| `40P01` | 409 | `deadlock_detected` | Взаимная блокировка. |
| `55P03` | 409 | `lock_not_available` | Недоступная блокировка. |

Зарезервированные коды для процедур участника 2 (`RAISE EXCEPTION USING ERRCODE = 'LB00N'`)
уже сведены в `BUSINESS_SQLSTATE_MAP`:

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

Прочие прикладные коды API: `validation_error` (422), `not_found` (404), `forbidden` (403),
`not_authenticated`/`invalid_token`/`invalid_credentials` (401), `reference_not_found` (422,
не найден автор/справочник при создании книги), `copy_in_use` (409, попытка удалить
недоступный экземпляр), `database_unavailable` (503), `database_error` (500).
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
- `0001_initial_schema` читает канонический `db/schema.sql` (локально —
  `../../db/schema.sql`, в образе backend — `/app/db/schema.sql`), создаёт 16 таблиц,
  индексы и комментарии, затем выдаёт права роли `LIBRARY_APP_USER` (по умолчанию
  `library_app`), если она существует. Имя роли проверяется регулярным выражением.
- Запуск: `cd backend && uv run alembic upgrade head`; в Compose — сервис `migrate`.
- **Правило для участников 2 и 3:** не изменяйте семантику уже применённой миграции `0001`.
  Добавляйте новые ревизии (`0002_...`, `0003_...`) с согласованными `revision`/
  `down_revision`, включайте в них `GRANT`/`EXECUTE` для новых объектов и обновляйте
  `db/schema.sql` и `db/er.dbml`. Миграция участника 2 с изменением существующих данных
  должна быть data-preserving (добавление/расширение с обратным заполнением без потери
  строк) и проверяться на копии существующей БД.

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
просрочки, активные и закрытые брони). Профиль `perf` создаёт 456 686 записей в основных
таблицах; полный прогон на локальной машине занял около 3 минут 39 секунд. Нагрузочные
данные следует хранить в отдельной БД (например, `library_perf`), не смешивая с `demo`.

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

## Тесты и линтеры

Backend-тесты — интеграционные: работают с реальным PostgreSQL, пересоздают тестовую БД
один раз за сессию (`DROP DATABASE ... WITH (FORCE)`, `CREATE DATABASE`, `alembic upgrade
head`) и очищают все 16 таблиц через `TRUNCATE ... RESTART IDENTITY CASCADE` между тестами.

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

Покрытие (25 тестов):

- `test_health_auth.py` — `/health`, вход/`/auth/me`, регистронезависимый логин, неверный
  пароль/неактивная запись, защита маршрутов и ролей, конверт ошибок валидации;
- `test_schema_constraints.py` — Alembic и 16 таблиц, ограничения справочников, каскады и
  `RESTRICT`, частичные уникальные индексы, 1:0..1 `loans`/`loan_returns`, состояния броней
  и штрафов, инварианты `user_accounts`, минимальные права `library_app`;
- `test_catalog_api.py` — полный CRUD каталога и фонда, фильтры/сортировка/пагинация,
  кириллический поиск в нижнем регистре, конфликты и ошибки ссылочной целостности;
- `test_scripts.py` — загрузчик книг и экземпляров (валидация, `load_errors`, батчи,
  дедупликация), демо-профиль генератора (инварианты и вход), план объёмов perf-профиля.

Линтеры и форматирование:

```bash
uv run ruff format --check app alembic scripts tests run_dev.py
uv run ruff check app alembic scripts tests run_dev.py
```

## Веб-интерфейс Streamlit

Файлы UI плоские (`ui/app.py`, `ui/api_client.py`, `ui/ui_helpers.py`, `ui/page_catalog.py`,
`ui/page_fund.py`) — без пакета `views/`, чтобы пути `st.Page(...)` были простыми. Все
запросы идут через `api_client.py` (HTTP, таймаут 15 с, Bearer-токен из
`st.session_state`, ошибки API преобразуются в `ApiError` и показываются пользователю с
кодом и деталями).

- **Вход (`app.py`)** — форма логина/пароля, подсказка с демо-учётными записями; после входа
  — боковая панель с логином, ролью и кнопкой «Выйти»; навигация через `st.navigation`.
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
  Статус экземпляра в UI только отображается — он должен меняться процедурами участника 2.

UI проверен локально headless-сценариями `streamlit.testing.v1.AppTest` против запущенного
API (вход/выход, разграничение ролей, поиск и пагинация каталога, полный CRUD книг,
экземпляров и справочников, отображение ошибок API). Автоматические UI-тесты в репозиторий
пока не добавлены — см. `TODO.md`.

## Docker и инфраструктура

- `backend/Dockerfile` — образ на `python:3.12-slim` с `uv`: ставит зависимости по
  `uv.lock` (`uv sync --frozen --no-dev`) в `/opt/venv`, копирует `backend/` и
  `db/schema.sql` в `/app/db/schema.sql` (нужен миграции `0001`). Используется и для `api`,
  и для одноразового `migrate`.
- `ui/Dockerfile` — `python:3.12-slim`, установка `ui/requirements.txt`, запуск Streamlit на
  `0.0.0.0:8501` в headless-режиме.
- `docker-compose.yml`:
  - `db` — `postgres:18-alpine`, healthcheck `pg_isready`, volume
    `postgres_data:/var/lib/postgresql` (в PostgreSQL 18 официальный образ хранит данные
    внутри `/var/lib/postgresql`), init-скрипт
    `./db/postgres/init:/docker-entrypoint-initdb.d:ro`;
  - `migrate` — собирается из `backend/Dockerfile`, запускает `alembic upgrade head`,
    получает `MIGRATION_DATABASE_URL`, `LIBRARY_APP_USER`, `DEMO_PASSWORD`, монтирует
    `./docs:/app/docs:ro` для примеров CSV; через него же удобно запускать генератор и
    загрузчик;
  - `api` — зависит от `db` (healthy) и `migrate` (completed successfully), healthcheck через
    `urllib.request` на `/health`, публикует `${API_PORT:-8000}:8000`;
  - `ui` — зависит от `api` (healthy), получает `API_BASE_URL=http://api:8000`, публикует
    `${UI_PORT:-8501}:8501`.
- `.dockerignore` исключает `.git`, `.env*` (кроме `.env.example`), виртуальные окружения,
  кэши, логи, `ui/`, `docs/`, `db/postgres/`, `db/er.dbml`, `data/`.
- `.env.example` содержит все переменные с пояснениями; секреты в репозиторий не
  коммитятся.

## Соглашения разработки и зоны ответственности

### Участник 1 (готово)

Данные и каталог, инфраструктура: `db/schema.sql`, `db/er.dbml`, init-скрипт роли, Alembic
и миграция `0001`, ядро backend (конфиг, БД, ошибки, JWT/пароли, health), ORM и API
каталога/фонда, генератор и загрузчик, Streamlit-каталог и управление фондом, Docker
Compose/Dockerfile, тесты, README/TODO.

### Участник 2 (следующий срез)

Циркуляция, БД-логика и транзакции: миграция `0002` с сохранением данных, PL/pgSQL
функции/процедуры, триггеры и аудит ≥2 сущностей, поддержание `book_copies.status`,
коды `LB001`–`LB009`, атомарные многотабличные операции, сценарий аномалии параллелизма и
его предотвращение, права на новые объекты, API/UI обслуживания (читатели, выдачи,
возвраты, брони, штрафы) и тесты. Подробный список — в `TODO.md`.

### Участник 3

Аналитика, производительность, развитие аутентификации и качества: представления и
материализованное представление с обновлением, ≥8 аналитических SQL-запросов,
индексы и `EXPLAIN (ANALYZE, BUFFERS)` на perf-БД, отчётные API/UI, кабинет читателя,
администрирование/аудит, CI, тесты производительности и аналитики, финальная проверка прав
и документации. Подробный список — в `TODO.md`.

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

- backend: `25 passed` (pytest, PostgreSQL 18.6), `ruff format --check` и `ruff check` без
  замечаний;
- миграция `0001` накатывается на чистую БД, создаёт 16 таблиц и права `library_app`;
  init-скрипт проверен на локальном PostgreSQL;
- генератор: полный профиль `demo` (3696 записей) и полный профиль `perf` (456 686 записей,
  ~3 мин 39 с) на локальном PostgreSQL;
- загрузчик: примеры `books.csv` (3 загружено / 1 отклонена) и `copies.csv`
  (3 загружено / 2 отклонены), ошибки в `load_errors`;
- API запущен локально (`run_dev.py`), `/health`, `/auth/login`, каталог и CRUD проверены;
- UI проверен через `streamlit.testing.v1.AppTest` (Streamlit 1.68, Python 3.12) против
  локального API — сценарии входа, ролей, каталога и CRUD фонда проходят без исключений;
- `docker compose --env-file .env.example config` завершается успешно и выдаёт валидную
  конфигурацию.

Известные ограничения текущего среза:

- Docker-демон в среде разработки не был запущен, поэтому `docker compose up --build` и
  работа контейнеров end-to-end локально **не выполнялись** — проверена только конфигурация
  Compose; это первый пункт для проверки на машине с Docker.
- Аналитики, представлений, материализованного представления, циркуляционных процедур,
  триггеров и аудита пока нет — это зоны участников 2 и 3 (см. `TODO.md`).
- Автоматические UI-тесты в репозитории отсутствуют; есть только временные smoke-сценарии
  AppTest.
- `ilike_ci` требует PostgreSQL с ICU (официальные сборки и Docker-образы его содержат).
- Полнотекстовый/триграммный поиск не реализован: используется `ILIKE` с ICU-коллацией;
  оптимизация запросов и индексы под аналитику — задача участника 3.
- Профиль `perf` не следует запускать в одну БД с `demo`.

## Документация

- [`TODO.md`](TODO.md) — статус участника 1 и подробный план работ участников 2 и 3.
- `docs/Техническое_задание_итоговый_курсовой_проект.pdf` — техническое задание.
- `db/schema.sql`, `db/er.dbml` — схема и ER-диаграмма.
- `docs/examples/books.csv`, `docs/examples/copies.csv` — примеры для загрузчика.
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

Коды ошибок: `LB001`–`LB009` (см. выше), `LB010` продление недоступно, `LB011` у читателя есть
книги или долги, `LB012` штраф уже закрыт, `P0002` объект не найден (404).
Сценарий конкурентности: `docs/concurrency.md`.
