FROM golang:1.26-alpine AS native-build
WORKDIR /src
COPY --from=native_logging / /src/
RUN CGO_ENABLED=0 go build -trimpath -ldflags='-s -w' -o /datalens-log .

FROM python:3.12-slim-trixie AS base

ARG APP_VERSION
ENV APP_VERSION=${APP_VERSION}
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libpq-dev libzstd1 login.defs passwd \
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
COPY --from=native-build /datalens-log /usr/local/bin/datalens-log
ENTRYPOINT ["/usr/local/bin/datalens-log", "backend", "--"]
CMD ["/app/docker-entrypoint.sh"]
ENV DJANGO_SETTINGS_MODULE=config.settings.prod
ARG DATALENS_ENVIRONMENT=production
ENV DATALENS_ENVIRONMENT=${DATALENS_ENVIRONMENT}

# Application code stays root-owned; only runtime data directories are writable.
RUN groupadd --gid 10001 datalens \
    && useradd --uid 10001 --gid datalens --no-create-home datalens \
    && mkdir -p /app/staticfiles /app/media \
    && chown datalens:datalens /app/staticfiles /app/media

USER 10001:10001
