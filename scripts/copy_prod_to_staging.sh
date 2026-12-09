#!/usr/bin/env bash
# Copies the production database into the staging database (see docs/DEPLOYMENT.md, "Staging").
# Production is only read (pg_dump). The staging database is REPLACED by the copy.
#
# Usage (the two addresses are the "External Database URL" of each database in Render; keep them out of git and chat):
#   export PROD_DATABASE_URL='postgresql://...production...'
#   export STAGING_DATABASE_URL='postgresql://...staging...'
#   ./scripts/copy_prod_to_staging.sh
#
# Suspend the staging API in Render before running it and resume it afterwards (it applies any new migrations on start).
set -euo pipefail

: "${PROD_DATABASE_URL:?Set PROD_DATABASE_URL to the production External Database URL}"
: "${STAGING_DATABASE_URL:?Set STAGING_DATABASE_URL to the staging External Database URL}"
command -v pg_dump >/dev/null && command -v pg_restore >/dev/null || { echo "Install the PostgreSQL client tools (version 16 or newer) first." >&2; exit 1; }

host_of() { printf '%s' "$1" | sed -E 's#^[a-z+]+://[^@]*@([^:/?]+).*#\1#'; }
db_of()   { printf '%s' "$1" | sed -E 's#^[a-z+]+://[^/]+/([^?]+).*#\1#'; }
prod_host=$(host_of "$PROD_DATABASE_URL"); staging_host=$(host_of "$STAGING_DATABASE_URL")
prod_db=$(db_of "$PROD_DATABASE_URL");     staging_db=$(db_of "$STAGING_DATABASE_URL")

if [ "$PROD_DATABASE_URL" = "$STAGING_DATABASE_URL" ] || { [ "$prod_host" = "$staging_host" ] && [ "$prod_db" = "$staging_db" ]; }; then
  echo "Refusing: production and staging point at the same database." >&2; exit 1
fi
case "$staging_db" in
  *staging*) ;;
  *) echo "Refusing: the staging database name ('$staging_db') does not contain 'staging'. Check you did not swap the two addresses." >&2; exit 1 ;;
esac

echo "Production : $prod_db on $prod_host (read only)"
echo "Staging    : $staging_db on $staging_host (will be REPLACED)"
read -r -p "Type 'replace staging' to continue: " answer
[ "$answer" = "replace staging" ] || { echo "Cancelled."; exit 1; }

dump="plato-prod-$(date +%Y%m%d-%H%M%S).dump"
echo "1/2 Backing up production to $dump ..."
pg_dump --format=custom --no-owner --no-acl --file "$dump" "$PROD_DATABASE_URL"

echo "2/2 Restoring into staging ..."
# --clean --if-exists drops and recreates each object; "does not exist" notices on a first run are normal
pg_restore --clean --if-exists --no-owner --no-acl --dbname "$STAGING_DATABASE_URL" "$dump" || echo "pg_restore finished with warnings (usually harmless on a first run; check the messages above)."

echo "Done. Resume plato-staging-api in Render so it applies any new migrations."
echo "The backup file $dump holds real data: keep it private and delete it when you no longer need it."
