#!/bin/sh
# Install/enable only after deployment approval. No credentials appear in argv.
# Monthly catalogue refresh. Ingestion publishes into the live catalogue, so an
# encrypted backup is taken first as the restore point; then ingestion runs and
# the frozen retrieval gates are re-measured (status: CATALOGUE_REPORT_DIR).
set -eu
umask 077
cd /srv/travel
release() {
  docker compose --env-file /srv/travel/.local/production.env \
    -p travel -f deploy/compose.production.yaml "$@"
}
archive="/backups/travel-$(date -u +%Y%m%dT%H%M%SZ).ctpb"
release --profile operations run --rm -T ops backup --archive "$archive"
exec release --profile catalogue run --rm -T catalogue --mode run
