# Производительность индексов и `EXPLAIN (ANALYZE, BUFFERS)`

## Стенд и методика

- PostgreSQL **18.6** (x86_64-windows, 64-bit), локальный экземпляр, БД `library_perf`.
- Размер БД после загрузки: около **141 МБ**.
- Профиль `generate_data --profile perf --reset --seed 42`: **457 022** записи,
  в том числе 240 279 выдач, 220 000 возвратов, 99 536 штрафов, 41 898 экземпляров,
  25 000 броней, 12 000 книг, 20 000 читателей.
- Схема до индексов: `alembic upgrade 0002_circulation`; после:
  `alembic upgrade head` (`0003_analytics`, 22 новых индекса, 4 view, 2 MV).
- Перед каждым снятием планов выполнялись `ANALYZE` (свежая статистика) и
  `REFRESH MATERIALIZED VIEW CONCURRENTLY` для MV. Кэш PostgreSQL прогрет
  предыдущими запросами; это локальная машина, поэтому абсолютные миллисекунды
  зависят от железа, загрузки и состояния кэша. Сравнивать имеет смысл порядок
  величин и выбранные планировщиком узлы, а не точные значения до десятых долей.
- Полный воспроизводимый набор запросов: [`db/perf/explain_queries.sql`](../db/perf/explain_queries.sql).
  Запросы обращаются к базовым таблицам и одинаковы до и после миграции 0003.

Команды воспроизведения (из корня репозитория, DSN владельца в переменных окружения):

```powershell
createdb -U library_owner library_perf
$env:MIGRATION_DATABASE_URL = 'postgresql+psycopg://library_owner:...@localhost:5432/library_perf'
$env:DATABASE_URL = 'postgresql+psycopg://library_app:...@localhost:5432/library_perf'
Push-Location backend
.\.venv\Scripts\python.exe -m alembic upgrade 0002_circulation
.\.venv\Scripts\python.exe -m scripts.generate_data --profile perf --reset `
  --dsn 'postgresql://library_owner:...@localhost:5432/library_perf'
Pop-Location
psql -U library_owner -d library_perf -c "ANALYZE"
psql -U library_owner -d library_perf -f db/perf/explain_queries.sql   # ДО

$env:MIGRATION_DATABASE_URL = 'postgresql+psycopg://library_owner:...@localhost:5432/library_perf'
Push-Location backend
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m scripts.refresh_analytics `
  --dsn 'postgresql://library_owner:...@localhost:5432/library_perf'
Pop-Location
psql -U library_owner -d library_perf -c "ANALYZE"
psql -U library_owner -d library_perf -f db/perf/explain_queries.sql   # ПОСЛЕ
```

## Сводка «до / после»

В таблице — `Execution Time` из `EXPLAIN (ANALYZE, BUFFERS)` и buffers верхнего
узла плана (`shared hit` + `read`). Планирование в замер не включено.

| # | Запрос | До, мс | После, мс | Ускорение | Buffers до → после | Ключевой узел после |
|---|---|---:|---:|---:|---|---|
| Q1 | Топ-10 книг за 7 дней | 211,068 | 46,942 | ≈4,5× | 6638 → 3032 | Bitmap Index Scan `loans_issued_at_idx`, затем Hash Join |
| Q2 | Фонд по категориям (агрегат по всему фонду) | 48,071 | 52,284 | ≈1× (шум) | 1217 → 1217 | Seq Scan `book_copies` + `books` (индексы не нужны) |
| Q3 | Просроченные активные выдачи, топ-100 | 153,478 | 3,235 | ≈47× | 1089 → 887 | Index Scan `loans_status_due_idx` (частичный) |
| Q4 | Оплаченные штрафы за 30 дней (count/sum) | 62,396 | 40,063 | ≈1,6× | 2448 → 2516 | Bitmap Index Scan `fines_status_assessed_idx` |
| Q5 | Брони книги 10799 по статусам | 5,131 | 0,354 | ≈14,5× | 320 → 17 | Index Only Scan `reservations_book_status_idx` |
| Q6 | История выдач читателя 18883, последние 20 | 157,597 | 0,331 | ≈476× | 3764 → 32 | Bitmap Index Scan `loans_reader_history_idx` |
| Q7 | Книги категории 3 и издательства 7, топ-20 | 2,815 | 0,533 | ≈5,3× | 352 → 33 | BitmapAnd `books_category_id_idx` + `books_publisher_id_idx` |

### Что видно по планам

- **Q1 (`loans_issued_at_idx`).** В perf-профиле почти все 240 279 выдач лежат
  в последних 90 днях, поэтому для окна 90 дней индекс неселективен: планировщик
  честно оставляет Seq Scan (проверено отдельно — 400 мс до/после). На окне 7 дней
  (~5,8 тыс. выдач) появляется `Bitmap Index Scan on loans_issued_at_idx`, время
  падает с 211 до 47 мс. Это иллюстрация того, что индекс полезен только при
  достаточной селективности условия.
- **Q2 (агрегат по всему фонду).** Запрос читает почти все строки `books` и
  `book_copies`; индексы по `category_id`/`status` здесь не применяются и не
  должны: Seq Scan дешевле. Аналогично устроены отчёты `fund` и `summary`.
- **Q3 (`loans_status_due_idx`).** Частичный индекс
  `(status, due_at) WHERE status='active'` позволил перейти от параллельного
  Bitmap Heap Scan с фильтром по `due_at` к Index Scan с ранним `LIMIT 100`;
  время сократилось примерно в 47 раз. Запрос использует то же условие просрочки
  по календарным суткам UTC, что и `v_active_loan_details`.
- **Q4 (`fines_status_assessed_idx`).** Для `status='unpaid'` в схеме 0002 уже
  есть частичный индекс `fines_reader_unpaid_idx`, поэтому новый составной индекс
  проверялся на статусе `paid` и диапазоне дат: Bitmap Index Scan по
  `(status, assessed_at)` вместо полного сканирования 99 536 строк (62 → 40 мс).
- **Q5 (`reservations_book_status_idx`).** Запрос по конкретной книге и статусам
  обслуживается Index Only Scan (Heap Fetches: 0), 5,1 → 0,35 мс. Для `waiting`
  по-прежнему может использоваться более узкий частичный
  `reservations_queue_idx` из 0002.
- **Q6 (`loans_reader_history_idx`).** Частичный `loans_reader_active_idx` из 0002
  покрывает только активные выдачи; для полной истории (возвраты, утраты) новый
  индекс `(reader_id, issued_at DESC)` даёт выборку 28 строк вместо Seq Scan по
  240 тыс. строк: 158 → 0,33 мс.
- **Q7 (`books_category_id_idx`, `books_publisher_id_idx`).** Планировщик
  объединяет два Bitmap Index Scan через BitmapAnd и читает 28 heap-блоков вместо
  полного сканирования 12 тыс. книг: 2,8 → 0,53 мс.

## Обновление материализованных представлений

На perf-БД `scripts.refresh_analytics` (владелец схемы, autocommit,
`REFRESH MATERIALIZED VIEW CONCURRENTLY`) показал:

- `mv_popular_books`: **12 000** строк, около **1,06 с**;
- `mv_library_monthly_stats`: **7** строк, около **0,76 с**.

Уникальные индексы `mv_popular_books_book_uq` и
`mv_library_monthly_stats_month_uq` обязательны для `CONCURRENTLY` и одновременно
обслуживают сортировку/поиск по `book_id` и месяцу. Обновление не блокирует
читателей; роль `library_app` не владеет MV и вызывает refresh только через
`SECURITY DEFINER` функцию `refresh_analytics()` (API администратора).

## Ограничения методики и что не вошло в замер

- `audit_log` в профиле `perf` пуст (0 строк), поэтому эффект индексов
  `audit_log_entity_idx`, `audit_log_changed_at_idx`, `audit_log_app_user_idx`
  на объёме не измерялся; корректность фильтрации и прав проверяется тестами
  `backend/tests/test_admin_api.py` и `test_analytics.py`. Индексы рассчитаны на
  рост журнала аудита при эксплуатации.
- Индексы под FK (`book_authors_author_id_idx`, `loans_copy_id_idx`,
  `fines_loan_id_idx`, `readers_category_idx` и др.) нужны для соединений,
  проверок ссылочной целостности и точечных выборок; на агрегатах по всему фонду
  они ожидаемо не используются.
- `pg_trgm` для `ILIKE`-поиска в каталоге не подключался: на 12 тыс. книг
  последовательное сканирование с фильтром остаётся дешёвым, а эффект trigram на
  ICU-коллации требует отдельного замера на реальном объёме.
- Все числа получены на прогретом кэше и локальном диске; для продакшена
  следует повторить замер на целевом железе и дополнительно смотреть
  `pg_stat_statements` и `track_io_timing`.
