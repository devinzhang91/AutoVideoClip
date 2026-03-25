import os

import uvicorn


def _backend_port() -> int:
    try:
        return int(os.getenv("BACKEND_PORT", "5481"))
    except ValueError:
        return 5481


def _backend_reload() -> bool:
    raw = str(os.getenv("BACKEND_RELOAD", "false")).strip().lower()
    return raw in {"1", "true", "yes", "on"}


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=_backend_port(),
        reload=_backend_reload(),
        access_log=False,
    )
