# Local project location and Git preparation

The project is on this Windows PC:

```text
C:\Users\osman\Documents\Codex\2026-10-24\files-pasted-by-the-user-you\outputs\ai-cultural-travel-planner
```

No cloud-to-PC migration was necessary. Source code, documentation, dependency locks, Compose configuration and the ignored local `.env` are in that directory. PostgreSQL data and the verified embedding model are stored separately in this PC's Docker Desktop named volumes (`cultural-travel_postgres_data` and `cultural-travel_ingestion_models`). They are not part of a Git checkout. Keep Docker Desktop's data when moving the source folder; do not run `docker compose down -v` unless intentionally deleting local data.

## Start locally

Start Docker Desktop, open PowerShell in the project folder, then run:

```powershell
docker compose up -d --wait db api
```

The existing catalogue and model volumes are already populated. The Phase 6 app is at [localhost:8000](http://localhost:8000/) and the saved demo at [localhost:8000/?demo=1](http://localhost:8000/?demo=1). API documentation is at [localhost:8000/docs](http://localhost:8000/docs); readiness is at [localhost:8000/health/ready](http://localhost:8000/health/ready). The API/database ports bind to loopback. Provider keys are placeholders, `ALLOW_LIVE=false`, and the ignored `.local/provider-policy.json` is empty. Build `frontend/dist` using [frontend setup](../frontend/README.md) on a fresh checkout; Compose mounts only that compiled folder read-only. Public deployment is not configured.

Phase 5 adds local provisional planning, owned saves, immutable revisions and narrow edits; follow the [planning API walkthrough](PHASE_5.md). Audit Batch 2 adds mutation reviews and execution controls; current readiness expects **`0006_execution`**. For an older installation, back up the database, build `api` and `migrate`, run `docker compose run --rm migrate`, then recreate `api`. See [Batch 2](BATCH_2.md) for the actual applied migration and verification. No API key is required for local search, opt-in estimated-walking plans or local approve/reject reviews.

Phase 6 uses those services through the browser. Use **localhost** at port 8000 for writes, matching the allowed Origin. Resource IDs in browser storage are origin-specific; keep the same entry point when resuming work. For an independently served demo when the API is off, run `npm run preview` in `frontend` and open `http://localhost:4173/?demo=1`. This does not require a provider key or execute a new plan. Developer runner output/build/dependencies are ignored; public screenshots and versioned licensed demo examples are retained for review.

## Environment and Git

- `.env` contains this PC's actual local settings and operator contact. It is ignored and must remain private. `.env.example` contains development placeholders and is intentionally eligible for Git.
- `.gitignore` excludes `.env` variants at any directory level, private key files, credentials folders, model weights, local backups, virtual environments, caches and generated dependencies/builds. Backend Docker context exclusions also prevent environment/private key files from entering image builds. Compose supplies only the variables each service needs.
- Git is initialized locally, with no commits and no remote configured at verification. Nothing has been committed or pushed. The working tree is intentionally unstaged for review.
- A later GitHub upload should include source, migrations, locked dependencies, documentation and permitted evaluation artifacts. Review `git status` and the staged diff before committing. Never add `.env`, downloaded weights, database dumps or private operational files with `git add -f`.

If relocating to another PC later, copy the private `.env` securely and export/restore the PostgreSQL volume separately. Git alone does not migrate the catalogue or Docker model volume. Preserve licence/attribution manifests when exporting source-backed data.
