FROM golang:1.26-alpine AS build
WORKDIR /src
COPY . .
RUN go test ./... && CGO_ENABLED=0 go build -trimpath -ldflags='-s -w' -o /datalens-log .
FROM scratch
COPY --from=build /datalens-log /datalens-log
