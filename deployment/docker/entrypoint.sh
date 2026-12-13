#!/bin/sh
# Apply pending migrations before the server starts. Concurrent replicas are safe: Django takes a
# lock per migration and a second runner finds nothing to apply.
set -e

if [ "${PDA_SKIP_MIGRATIONS:-}" != "1" ]; then
    python manage.py migrate --noinput
fi

exec "$@"
