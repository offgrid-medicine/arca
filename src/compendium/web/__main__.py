"""Uvicorn entry point: ``python -m compendium.web --db <path> --port <n>``."""

import argparse
from pathlib import Path

import uvicorn

from compendium.web.app import create_app, zim_metadata_from_dir, zim_names_from_dir


def main() -> None:
    parser = argparse.ArgumentParser(prog="compendium.web")
    parser.add_argument("--db", type=Path, required=True, help="formulary.db path")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--kiwix-base-url", default="http://localhost:8080")
    parser.add_argument(
        "--zims-dir",
        type=Path,
        default=None,
        help="directory of servable *.zim files; hub cards link only to "
        "these (no kiwix links when omitted). A zims.json catalog written "
        "by the pipeline supplies titles and language markers.",
    )
    parser.add_argument(
        "--curriculum",
        type=Path,
        default=None,
        help="curriculum.yaml for the schools learning paths; defaults to "
        "./curriculum.yaml when present. The hub loads and validates it at "
        "startup and refuses to start on an invalid curriculum.",
    )
    args = parser.parse_args()
    zim_names = zim_names_from_dir(args.zims_dir) if args.zims_dir else None
    zim_meta = zim_metadata_from_dir(args.zims_dir) if args.zims_dir else None
    curriculum_path = args.curriculum
    if curriculum_path is None and Path("curriculum.yaml").is_file():
        curriculum_path = Path("curriculum.yaml")
    app = create_app(
        args.db,
        kiwix_base_url=args.kiwix_base_url,
        zim_names=zim_names,
        zim_meta=zim_meta,
        curriculum_path=curriculum_path,
    )
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
