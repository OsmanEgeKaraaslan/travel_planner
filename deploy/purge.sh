#!/bin/sh
# Install/enable only after deployment approval. No credentials appear in argv.
# Erases content of revoked/expired sessions (promised within 24 hours).
set -eu
umask 077
cd /srv/travel
exec docker compose --env-file /srv/travel/.local/production.env \
  -p travel -f deploy/compose.production.yaml --profile operations \
  run --rm -T ops purge
