ARG POSTGRES_BASE_IMAGE=registry.access.redhat.com/hi/postgresql:18@sha256:a9d453fb2d508d2a0cefaf18c7305bf72cb6238922830247f6eff842fc952776
FROM golang:1.26-alpine AS native-build
WORKDIR /src
COPY --from=native_logging / /src/
RUN CGO_ENABLED=0 go build -trimpath -ldflags='-s -w' -o /datalens-log .

FROM ${POSTGRES_BASE_IMAGE} AS production
COPY --from=native-build /datalens-log /usr/local/bin/datalens-log
ARG APP_VERSION
ENV APP_VERSION=${APP_VERSION} DATALENS_ENVIRONMENT=production
ENTRYPOINT ["/usr/local/bin/datalens-log", "postgres", "--", "/usr/bin/docker-entrypoint.sh"]
CMD ["postgres"]
