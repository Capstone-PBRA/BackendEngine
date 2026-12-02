#!/bin/sh
# Container entry point: bring the database schema up to date, then serve the API.
#
# Migrations run here, before the API accepts traffic, so a deploy never serves
# code against an older schema. Two replicas starting at once are safe: Alembic
# takes an advisory lock (migrations/env.py), so the second waits, then finds
# nothing left to do.
set -eu

if [ "${PBRA_REPOSITORY:-memory}" = "postgres" ] && [ "${PBRA_MIGRATE_ON_START:-1}" != "0" ]; then
    echo "start.sh: applying database migrations"
    alembic upgrade head
fi

# exec: uvicorn replaces this shell, so it receives the platform's stop signal
# directly and shuts down cleanly. --proxy-headers: Azure's ingress terminates
# HTTPS and forwards the original scheme and client address.
exec uvicorn api.main:app \
    --host 0.0.0.0 \
    --port "${PORT:-8000}" \
    --proxy-headers \
    --forwarded-allow-ips "*"
