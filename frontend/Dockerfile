FROM golang:1.26-alpine AS native-build
WORKDIR /src
COPY --from=native_logging / /src/
RUN CGO_ENABLED=0 go build -trimpath -ldflags='-s -w' -o /datalens-log .

FROM node:20-alpine AS deps
WORKDIR /app
COPY package*.json ./
RUN npm ci

FROM deps AS dev
WORKDIR /app
COPY . .
EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]

FROM deps AS build
WORKDIR /app
COPY . .
ARG APP_VERSION
ARG DATALENS_ENVIRONMENT=production
RUN DATALENS_ENVIRONMENT="$DATALENS_ENVIRONMENT" APP_VERSION="$APP_VERSION" node scripts/logging-metadata.mjs
RUN npm run build

# Opt-in on-prem candidate. Keep the existing production target below for current CI.
# Build/runtime verification awaits the coordinated fresh-image release decision.
FROM registry.access.redhat.com/hi/nginx@sha256:6174f18fe74728fca3b281993e71d804338daa2116425eb210bc143e087ccddc AS onprem
COPY --from=native-build /datalens-log /usr/local/bin/datalens-log
ARG APP_VERSION
ARG DATALENS_ENVIRONMENT=production
ENV APP_VERSION=${APP_VERSION} DATALENS_ENVIRONMENT=${DATALENS_ENVIRONMENT}
ENTRYPOINT ["/usr/local/bin/datalens-log", "frontend", "--", "/usr/sbin/nginx"]
CMD ["-c", "/etc/nginx/nginx.conf", "-e", "/dev/stderr", "-g", "daemon off;"]
COPY --from=build /app/logging-metadata.conf /etc/nginx/conf.d/00-logging-metadata.conf
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx/onprem.conf /etc/nginx/conf.d/default.conf
ENV TZ=UTC
EXPOSE 8080

# Railway uses a separate unprivileged runtime so local Compose keeps its port mapping.
FROM nginx/nginx-unprivileged:stable-alpine@sha256:4d4a6da0f8f556d28219a23cf9560936a6c340575989adb5446e56847bf74829 AS railway
USER root
RUN apk upgrade --no-cache busybox busybox-binsh ssl_client
USER 101
COPY --from=native-build /datalens-log /usr/local/bin/datalens-log
ARG APP_VERSION
ARG DATALENS_ENVIRONMENT=staging
ENV APP_VERSION=${APP_VERSION} DATALENS_ENVIRONMENT=${DATALENS_ENVIRONMENT}
ENV BACKEND_UPSTREAM=http://backend:8000 NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 NGINX_LISTEN_PORT=8080 TZ=UTC
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/logging-metadata.conf /etc/nginx/conf.d/00-logging-metadata.conf
COPY --from=build /app/dist /usr/share/nginx/html
ENTRYPOINT ["/usr/local/bin/datalens-log", "frontend", "--", "/docker-entrypoint.sh"]
CMD ["nginx", "-g", "daemon off;"]

FROM nginx:1.27-alpine AS production
COPY --from=native-build /datalens-log /usr/local/bin/datalens-log
ARG APP_VERSION
ARG DATALENS_ENVIRONMENT=production
ENV APP_VERSION=${APP_VERSION} DATALENS_ENVIRONMENT=${DATALENS_ENVIRONMENT}
ENTRYPOINT ["/usr/local/bin/datalens-log", "frontend", "--", "/docker-entrypoint.sh"]
CMD ["nginx", "-g", "daemon off;"]
ENV BACKEND_UPSTREAM=http://backend:8000
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 NGINX_LISTEN_PORT=80
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/logging-metadata.conf /etc/nginx/conf.d/00-logging-metadata.conf
COPY --from=build /app/dist /usr/share/nginx/html
ENV TZ=UTC
EXPOSE 80
