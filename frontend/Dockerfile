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
RUN npm run build

# Opt-in on-prem candidate. Keep the existing production target below for current CI.
# Build/runtime verification awaits the coordinated fresh-image release decision.
FROM registry.access.redhat.com/hi/nginx@sha256:6174f18fe74728fca3b281993e71d804338daa2116425eb210bc143e087ccddc AS onprem
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx/onprem.conf /etc/nginx/conf.d/default.conf
EXPOSE 8080

FROM nginx:1.27-alpine AS production
ENV BACKEND_UPSTREAM=http://backend:8000
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
