"""A ten-line phone push over ntfy (stdlib only: the plugin must not import the owner's tools)."""
from __future__ import annotations

import urllib.request


def send(url, topic, title, message, priority="default", tags="", click="", timeout=5):
    """POST `message` to `<url>/<topic>`; True only for a 2xx answer."""
    headers = {"Title": title, "Priority": priority, "Tags": tags}
    if click:
        headers["Click"] = click
    req = urllib.request.Request("%s/%s" % (url.rstrip("/"), topic), data=message.encode("utf-8"), method="POST",
                                 headers={k: v for k, v in headers.items() if v})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return 200 <= r.status < 300
