"""Probe each listener and the authenticated objective worker status."""

import json
import os
from pathlib import Path
from urllib.request import Request, urlopen


def probe(port, *, token=None, path="/health"):
    request = Request(f"http://127.0.0.1:{port}{path}")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    with urlopen(request, timeout=3) as response:
        state = json.load(response)
    if state.get("ok") is not True and state.get("status") != "ok":
        raise RuntimeError(f"Web component on port {port} is degraded")


if __name__ == "__main__":
    for port in (18081, 18083):
        probe(port)
    probe(8094, path="/admin/health")
    probe(
        8094, token=Path(os.environ["WAKFU_OBJECTIVES_TOKEN_FILE"]).read_text().strip()
    )
