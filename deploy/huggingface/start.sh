#!/bin/sh
# Runtime entry for the Hugging Face Space. The demo cases are already seeded in the image.
set -eu

STORAGE="${SAAKSHYA_STORAGE_DIR:-/app/storage}"
mkdir -p "$STORAGE"

if [ -z "${SAAKSHYA_JWT_SECRET:-}" ]; then
    if [ ! -s "$STORAGE/.jwt-secret" ]; then
        (umask 077; head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$STORAGE/.jwt-secret")
    fi
    SAAKSHYA_JWT_SECRET="$(cat "$STORAGE/.jwt-secret")"
    export SAAKSHYA_JWT_SECRET
fi

exec uvicorn saakshya.api.app:create_site --factory --host 0.0.0.0 --port 7860
