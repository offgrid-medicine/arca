"""Uvicorn entry point: ``python -m compendium.web --db <path> --port <n>``."""

import argparse
import os
from pathlib import Path

import uvicorn

from compendium.web.app import create_app, zim_metadata_from_dir, zim_names_from_dir

WEB_PACKAGE_DIR = Path(__file__).parent


def main() -> None:
    parser = argparse.ArgumentParser(prog="compendium.web")
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="formulary.db path; defaults to the ARCA_DB environment "
        "variable when omitted",
    )
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--kiwix-base-url", default="http://localhost:8080")
    parser.add_argument(
        "--zims-dir",
        type=Path,
        default=None,
        help="directory of servable *.zim files; hub cards link only to "
        "these (no kiwix links when omitted). A zims.json catalog written "
        "by the pipeline supplies titles and language badges.",
    )
    parser.add_argument(
        "--curriculum",
        type=Path,
        default=None,
        help="curriculum.yaml for the schools learning paths; defaults to "
        "./curriculum.yaml when present. The hub loads and validates it at "
        "startup and refuses to start on an invalid curriculum.",
    )
    parser.add_argument(
        "--university-url",
        nargs="?",
        const="http://127.0.0.1:8082",
        default=None,
        help="enable the University destination (Kolibri): a bare flag "
        "uses the default upstream http://127.0.0.1:8082, a value "
        "overrides it. The hub renders the University card and nav entry, "
        "and /learn/ redirects clients to Kolibri on the appliance host "
        "at that URL's port. Omit on appliances without the university "
        "pack.",
    )
    parser.add_argument(
        "--people-url",
        nargs="?",
        const="http://127.0.0.1:8084",
        default=None,
        help="enable the Administration destination (arca-people, identity "
        "pack): a bare flag uses the default upstream "
        "http://127.0.0.1:8084, a value overrides it. The hub renders the "
        "Administration card and nav entry, and /admin/ redirects clients "
        "to the people service on the appliance host at that URL's port. "
        "Omit on appliances without the identity pack.",
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help="live-reload dev server: uvicorn watches the web package "
        "(templates and CSS included) and restarts on any change. The app "
        "is rebuilt per reload by compendium.web.dev from ARCA_* env vars "
        "exported from these CLI args.",
    )
    args = parser.parse_args()
    db = args.db if args.db is not None else os.environ.get("ARCA_DB")
    if not db:
        parser.error("--db is required (or set the ARCA_DB environment variable)")
    db = Path(db)
    curriculum_path = args.curriculum
    if curriculum_path is None and Path("curriculum.yaml").is_file():
        curriculum_path = Path("curriculum.yaml")
    if args.reload:
        # The reloader re-imports compendium.web.dev in a fresh process per
        # reload; the CLI args reach it through the environment.
        os.environ["ARCA_DB"] = str(db)
        os.environ["ARCA_KIWIX_URL"] = args.kiwix_base_url
        if args.zims_dir is not None:
            os.environ["ARCA_ZIMS_DIR"] = str(args.zims_dir)
        if curriculum_path is not None:
            os.environ["ARCA_CURRICULUM"] = str(curriculum_path)
        if args.university_url:
            os.environ["ARCA_UNIVERSITY_URL"] = args.university_url
        if args.people_url:
            os.environ["ARCA_PEOPLE_URL"] = args.people_url
        uvicorn.run(
            "compendium.web.dev:app",
            host=args.host,
            port=args.port,
            reload=True,
            reload_dirs=[str(WEB_PACKAGE_DIR)],
            # uvicorn's reload filter defaults to *.py; templates and CSS
            # must restart the server too (the whole point of the flag).
            reload_includes=["*.html", "*.css"],
        )
        return
    zim_names = zim_names_from_dir(args.zims_dir) if args.zims_dir else None
    zim_meta = zim_metadata_from_dir(args.zims_dir) if args.zims_dir else None
    app = create_app(
        db,
        kiwix_base_url=args.kiwix_base_url,
        zim_names=zim_names,
        zim_meta=zim_meta,
        curriculum_path=curriculum_path,
        university_url=args.university_url,
        people_url=args.people_url,
    )
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
