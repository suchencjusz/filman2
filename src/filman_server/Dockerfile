FROM python:3.11-alpine AS builder

RUN apk add --no-cache build-base pkgconf mariadb-dev

RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

COPY src/filman_server/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt


FROM python:3.11-alpine

RUN apk add --no-cache mariadb-connector-c tzdata

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app

# Alembic config and migrations (needed for runtime migrations)
COPY alembic.ini ./
COPY migrations ./migrations

COPY src/filman_server ./src/filman_server
COPY src/filman_crawler ./src/filman_crawler

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/src \
    RUN_MIGRATIONS_ON_STARTUP=1

CMD ["python", "-m", "filman_server.main"]
