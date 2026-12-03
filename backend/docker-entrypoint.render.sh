#!/bin/sh
set -e

# Each step says what it is doing, so a slow or stuck start shows in the Render logs where it stopped.
echo "[start] preparing the upload folder $STW_UPLOAD_DIR"
mkdir -p "$STW_UPLOAD_DIR"
# Render mounts the persistent disk as root. Hand it to the app user once; walking every uploaded file (training videos pile up)
# on each start can take very long, so it is skipped when the folder already belongs to the app user.
if [ "$(stat -c %u "$STW_UPLOAD_DIR")" != "10001" ]; then
  echo "[start] giving the upload folder to the app user"
  chown -R 10001 "$STW_UPLOAD_DIR"
fi

# One worker: the in-process scheduler must run once. Duplicate generation is also blocked by database constraints.
# lock_timeout: a migration that waits more than a minute for a database lock fails with an error instead of hanging the deploy.
echo "[start] running database migrations"
exec setpriv --reuid=10001 --regid=10001 --clear-groups sh -c \
  'PGOPTIONS="-c lock_timeout=60000" alembic upgrade head && echo "[start] migrations done, starting the server" && exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers 1 --proxy-headers'
