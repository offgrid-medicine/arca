"""Uvicorn entry point: ``python -m compendium.web --db <path> --port <n>``."""

import argparse
from pathlib import Path

import uvicorn

from compendium.web.app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(prog="compendium.web")
    parser.add_argument("--db", type=Path, required=True, help="formulary.db path")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--kiwix-base-url", default="http://localhost:8080")
    args = parser.parse_args()
    app = create_app(args.db, kiwix_base_url=args.kiwix_base_url)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
