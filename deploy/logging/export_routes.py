"""Run inside a configured Django backend to export only static route templates."""

import json

import django

django.setup()
from django.urls import URLResolver, get_resolver  # noqa: E402

routes = []


def walk(patterns, prefix=""):
    for entry in patterns:
        route = str(entry.pattern)
        if prefix:
            route = prefix + route.removeprefix("^")
        if isinstance(entry, URLResolver):
            walk(entry.url_patterns, route)
        else:
            routes.append(route if len(route) <= 240 else "matched")


walk(get_resolver().url_patterns)
print(json.dumps(sorted(set(routes)), indent=2))
