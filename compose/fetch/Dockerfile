# ===========================================================================
# Fetch-only runtime image (Celery beat + sync worker, no GPU)
# ---------------------------------------------------------------------------
# Runs the full-market TuShare fetch stack on a home NAS (deploy/fetch/ and
# docs/how-to/runbook-full-market-sync.md). It is the local Django image MINUS
# the Node/frontend stage, the heavy lazy-loaded packages, collectstatic and the
# migrate entrypoint: the fetch worker only makes outbound TuShare calls and
# talks to the shared PostgreSQL/Redis, so this image has no SPA, no static
# bundle and publishes no port.
#
# Dependencies come from the hash-pinned requirements/fetch.txt (PR2 of the
# full-market campaign), which drops torch, lightgbm, scikit-learn, mlflow,
# akshare and boto3 from the base stack.
# ===========================================================================
FROM python:3.15-slim

# set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# set work directory
WORKDIR /app

# install dependencies
# The lockfile carries a hash per wheel (uv pip compile --generate-hashes), so pip
# must run in --require-hashes mode. The index is an ARG so a build host can point
# at another mirror with --build-arg; the default is the Aliyun mirror because
# Tsinghua returned 403 from this LAN on 2027-01-01.
#
# No TA-Lib C build step is needed: TA-Lib >= 0.6 ships manylinux wheels that bundle
# the C library (the same claim .github/workflows/ci.yml pins the interpreter with:
# "no apt build step is needed"), so the wheel in fetch.txt installs on its own and
# no apt-get/build-essential/libgomp1 layer is carried into the image. If a future
# wheel ever stops bundling the library, fall back to the source-build stage in
# compose/local/django/Dockerfile: apt-get install build-essential libgomp1 wget,
# fetch ta-lib-0.4.0-src.tar.gz, ./configure --prefix=/usr && make && make install,
# then purge the build tools before pip install.
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
COPY ./requirements/ /app/requirements/
RUN pip install --no-cache-dir --require-hashes -r /app/requirements/fetch.txt -i "$PIP_INDEX_URL"

# Celery launchers. The worker launcher is fetch-specific: the local one defaults to
# the ops/backtest/train/etf queues and passes no concurrency, while this stack must
# consume only the provider-facing `sync` queue with an explicit concurrency. The
# beat launcher is reused from the local image verbatim (same DatabaseScheduler, same
# /app/celerybeat.pid path, no local-only settings or migrate step).
COPY ./compose/fetch/start-celeryworker /usr/local/bin/start-celeryworker
RUN sed -i 's/\r//' /usr/local/bin/start-celeryworker
RUN chmod +x /usr/local/bin/start-celeryworker

COPY ./compose/local/django/start-celerybeat /usr/local/bin/start-celerybeat
RUN sed -i 's/\r//' /usr/local/bin/start-celerybeat
RUN chmod +x /usr/local/bin/start-celerybeat

# copy project (no frontend build stage: this image serves nothing)
COPY . .

# Default process is the sync worker. deploy/fetch/docker-compose.yml runs both
# services off this image and overrides the command for the beat container.
CMD ["sh", "-c", "exec /usr/local/bin/start-celeryworker"]
