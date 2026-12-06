"""Single bounded-worker HTTP probe; start.py enforces the wall-clock deadline."""

import json
import socket
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def probe(origin, bind):
    url = urlsplit(origin)
    # Confirm the browser hostname actually addresses this host, not another healthy stack.
    addresses = socket.getaddrinfo(
        url.hostname, url.port or 80, socket.AF_INET, socket.SOCK_STREAM
    )
    for address in {a[4][0] for a in addresses}:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind((address, 0))
            break
        except OSError:
            continue
    else:
        return False
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    local = (
        "http://"
        + ("127.0.0.1" if bind == "0.0.0.0" else bind)
        + ":"
        + str(url.port or 80)
    )
    for base in dict.fromkeys([local, origin]):
        for path in ["/", "/health/"]:
            request = urllib.request.Request(base + path, headers={"Host": url.netloc})
            with opener.open(request, timeout=5) as response:
                if response.status != 200:
                    return False
                if path == "/":
                    if "text/html" not in response.headers.get("Content-Type", ""):
                        return False
                elif json.loads(response.read(65536)) != {"status": "ok"}:
                    return False
    return True


if __name__ == "__main__":
    try:
        ok = len(sys.argv) == 3 and probe(sys.argv[1], sys.argv[2])
    except (OSError, ValueError, urllib.error.URLError):
        ok = False
    sys.exit(0 if ok else 1)
