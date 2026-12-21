#!/bin/sh
# Создание роли приложения library_app при первичной инициализации PostgreSQL.
# Скрипт выполняется официальным образом postgres в /docker-entrypoint-initdb.d
# только при создании нового кластера (пустой volume postgres_data).
#
# Роль приложения не является владельцем схемы: DDL и миграции выполняет
# POSTGRES_USER (library_owner), а права library_app выдаются в миграции 0001
# и последующих миграциях.
set -eu

APP_USER="${LIBRARY_APP_USER:-library_app}"
APP_PASSWORD="${LIBRARY_APP_PASSWORD:?Не задана переменная LIBRARY_APP_PASSWORD}"

psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" \
    -v app_user="$APP_USER" \
    -v app_password="$APP_PASSWORD" <<'EOSQL'
SELECT format(
    'CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD %L',
    :'app_user',
    :'app_password'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')
\gexec

SELECT format(
    'GRANT CONNECT ON DATABASE %I TO %I',
    current_database(),
    :'app_user'
)
\gexec
EOSQL

echo "Роль приложения ${APP_USER} создана (без прав владельца схемы)."
