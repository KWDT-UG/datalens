FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libpq-dev libzstd1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements/ ./requirements/
RUN pip install --no-cache-dir -r requirements/base.txt

COPY . .
RUN chmod 0755 /app/docker-entrypoint.sh

EXPOSE 8000
CMD ["/app/docker-entrypoint.sh"]

# Keep bind-mounted development commands able to create migrations and fixtures.
FROM base AS development
RUN pip install --no-cache-dir -r requirements/dev.txt

# The default/final target is the unprivileged deployable runtime.
FROM base AS production
ENV DJANGO_SETTINGS_MODULE=config.settings.prod

# Application code stays root-owned; only runtime data directories are writable.
RUN groupadd --gid 10001 datalens \
    && useradd --uid 10001 --gid datalens --no-create-home datalens \
    && mkdir -p /app/staticfiles /app/media \
    && chown datalens:datalens /app/staticfiles /app/media

USER 10001:10001
