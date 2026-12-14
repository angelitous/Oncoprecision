"""Run the OncoPrecision local-only research API."""

from __future__ import annotations

import os
import uvicorn

from oncoprecision_platform.api import create_app


def main() -> None:
    host = os.environ.get("OP_API_HOST", "127.0.0.1")
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("The research API binds to loopback only; remote binding is disabled.")
    port = int(os.environ.get("OP_API_PORT", "8765"))
    if not 1 <= port <= 65535:
        raise SystemExit("OP_API_PORT must be between 1 and 65535.")
    app = create_app()
    uvicorn.run(app, host=host, port=port, access_log=False)


if __name__ == "__main__":
    main()
