#!/bin/sh
set -eu

# Replace the shell so the Gunicorn master receives container stop signals.
exec gunicorn --config python:config.gunicorn config.wsgi:application --bind "[::]:${PORT:-8000}"
