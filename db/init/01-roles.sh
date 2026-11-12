#!/bin/sh
# Runs once, on the first start of an empty Postgres volume (docker-entrypoint-initdb.d).
# Creates the roles; the schema itself comes from the migrations (`nvc-service migrate`).
#
#   nvc_admin    LOGIN  owns the database and the schema, runs the migrations
#   app_write    group  read and write the service data (API and build worker)
#   app_read     group  read reference data, history and views only (support, analytics)
#   nvc_app      LOGIN  member of app_write: the API and the worker connect as it
#   nvc_support  LOGIN  member of app_read: read-only access, sees e-mails masked
#
# None of them is a superuser. Passwords come from .env and are stored as SCRAM-SHA-256.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v db="$POSTGRES_DB" \
    -v admin_password="$NVC_ADMIN_PASSWORD" \
    -v app_password="$NVC_APP_PASSWORD" \
    -v support_password="$NVC_SUPPORT_PASSWORD" <<'SQL'
SET password_encryption = 'scram-sha-256';
CREATE ROLE nvc_admin LOGIN PASSWORD :'admin_password';
CREATE ROLE app_write NOLOGIN;
CREATE ROLE app_read NOLOGIN;
CREATE ROLE nvc_app LOGIN PASSWORD :'app_password' IN ROLE app_write;
CREATE ROLE nvc_support LOGIN PASSWORD :'support_password' IN ROLE app_read;
ALTER DATABASE :"db" OWNER TO nvc_admin;
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO app_read, app_write;
SQL
