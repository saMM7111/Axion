#!/bin/sh
set -eu

if [ "$AXION_DB_USER" = "$POSTGRES_USER" ] || [ "$AXION_DB_USER" = axion_runtime ]; then
    echo "Choose a distinct database runtime user" >&2
    exit 1
fi

psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set ON_ERROR_STOP=1 <<'SQL'
SET log_statement TO 'none';
SET log_min_error_statement TO 'panic';
\getenv runtime_user AXION_DB_USER
\getenv runtime_password AXION_DB_PASSWORD
CREATE ROLE axion_runtime NOLOGIN;
CREATE ROLE :"runtime_user" LOGIN PASSWORD :'runtime_password';
GRANT axion_runtime TO :"runtime_user";
GRANT USAGE ON SCHEMA public TO axion_runtime;
SQL
