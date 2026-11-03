#!/bin/sh
# Install/enable only after Batch 6 approval. No credentials appear in argv.
set -eu
umask 077
cd /srv/travel
archive="/backups/travel-$(date -u +%Y%m%dT%H%M%SZ).ctpb"
exec docker compose --env-file /srv/travel/.local/production.env \
  -p travel -f deploy/compose.production.yaml --profile operations \
  run --rm -T ops backup --archive "$archive"
