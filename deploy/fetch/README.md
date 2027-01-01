# Fetch-only NAS stack (Celery beat + sync worker)

> **Authoritative runbook: investment-kb `xuanji/runbooks/runbook-full-market-sync.md`** (this directory holds the compose assets only; the deploy scripts live in the HomeServer repo).
> `.env` sits beside `docker-compose.yml` (mode 0600, never committed). Variable names: `DATABASE_URL`, `CELERY_BROKER_URL`, `REDIS_URL` (with the ACL username, `redis://user:pass@host:6379/1`), `TUSHARE_TOKEN`, `DJANGO_SECRET_KEY`, `DJANGO_SETTINGS_MODULE=config.settings.local`, `DJANGO_READ_DOT_ENV_FILE=False`, `DJANGO_DEBUG=False`, `HISTORICAL_DATA_FLOOR=2010-01-01`, `CELERY_WORKER_QUEUES=sync`, `CELERY_WORKER_CONCURRENCY=3`.
> Both containers build from `./src` (the repo tarball the deploy script drops beside this file) as `finance_fetch:local`, share the pinned bridge `br-fetch`, and publish no ports (outbound only).
> Added 2027-01-02 with PR4 of the full-market campaign; see `docs/how-to/runbook-full-market-sync.md` for the compatibility stub.
