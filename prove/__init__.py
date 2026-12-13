"""Prove: turn research notes into a venue-formatted paper."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

try:  # trust the OS certificate store (needed behind TLS-inspecting proxies)
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

try:
    from dotenv import load_dotenv

    # run by the server, settings arrive in the environment and API keys only from the person asking, never from .env
    if not os.environ.get("PROVE_NO_DOTENV"):
        load_dotenv(ROOT / ".env")
except ImportError:
    pass

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def log(message: str) -> None:
    print(message, flush=True)
