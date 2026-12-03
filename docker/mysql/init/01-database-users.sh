#!/bin/sh
# Creates the two least-privilege MySQL users the stack uses.
#
#   $MYSQL_MIGRATE_USER  owns the schema: DDL and DML, only used by the
#                        `api-migrate` job (`alembic upgrade head`).
#   $MYSQL_APP_USER      DML only on the schema: SELECT/INSERT/UPDATE/DELETE,
#                        never DDL. Used by the API and the seed jobs, so a
#                        compromised application process cannot change the
#                        schema it runs against.
#
# The MySQL image runs this once, before accepting real connections, when it
# initialises an empty data directory (/docker-entrypoint-initdb.d). An
# existing MySQL volume is NOT re-provisioned: after changing these variables,
# reset the volume once (`docker compose down -v`) as documented.
#
# Passwords are interpolated into SQL string literals: do not use single quotes.
#
# This file is sourced by the image's entrypoint, so it must not change shell
# options (`set -u` there would break later entrypoint code). The `:?` checks
# below fail on their own when a variable is missing.

: "${MYSQL_ROOT_PASSWORD:?MYSQL_ROOT_PASSWORD is required}"
: "${MYSQL_DATABASE:?MYSQL_DATABASE is required}"
: "${MYSQL_APP_USER:?MYSQL_APP_USER is required}"
: "${MYSQL_APP_PASSWORD:?MYSQL_APP_PASSWORD is required}"
: "${MYSQL_MIGRATE_USER:?MYSQL_MIGRATE_USER is required}"
: "${MYSQL_MIGRATE_PASSWORD:?MYSQL_MIGRATE_PASSWORD is required}"

# DROP + CREATE instead of CREATE IF NOT EXISTS + GRANT: grants are additive in
# MySQL, so re-running this must not leave a previously over-privileged user in
# place. The hook only runs against a fresh data directory anyway.
mysql --protocol=socket -uroot -hlocalhost --password="$MYSQL_ROOT_PASSWORD" <<SQL
DROP USER IF EXISTS '${MYSQL_MIGRATE_USER}'@'%';
CREATE USER '${MYSQL_MIGRATE_USER}'@'%' IDENTIFIED BY '${MYSQL_MIGRATE_PASSWORD}';
GRANT ALL PRIVILEGES ON \`${MYSQL_DATABASE}\`.* TO '${MYSQL_MIGRATE_USER}'@'%';

DROP USER IF EXISTS '${MYSQL_APP_USER}'@'%';
CREATE USER '${MYSQL_APP_USER}'@'%' IDENTIFIED BY '${MYSQL_APP_PASSWORD}';
GRANT SELECT, INSERT, UPDATE, DELETE ON \`${MYSQL_DATABASE}\`.* TO '${MYSQL_APP_USER}'@'%';
SQL

echo "created database users: ${MYSQL_MIGRATE_USER} (DDL+DML), ${MYSQL_APP_USER} (DML only)"
