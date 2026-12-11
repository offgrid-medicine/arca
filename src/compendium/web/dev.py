"""Env-driven app factory for uvicorn's reload mode.

``python -m compendium.web --reload`` runs uvicorn against the import
string ``compendium.web.dev:app``: the reloader spawns a fresh
interpreter per reload, so the app must be rebuildable from the
environment alone. ``__main__`` exports its CLI args as these variables
before exec'ing uvicorn:

- ``ARCA_DB`` (required) — path to ``formulary.db``; importing this
  module without it raises immediately, naming the variable.
- ``ARCA_ZIMS_DIR`` — directory of servable ``*.zim`` files plus the
  pipeline's ``zims.json`` catalog; same semantics as ``--zims-dir``.
- ``ARCA_KIWIX_URL`` — kiwix base URL (default ``http://localhost:8080``).
- ``ARCA_CURRICULUM`` — path to ``curriculum.yaml`` for the schools
  learning paths.
- ``ARCA_UNIVERSITY_URL`` — Kolibri upstream URL; enables the University
  card/nav and the ``/learn/`` redirect, same semantics as
  ``--university-url``.
- ``ARCA_PEOPLE_URL`` — arca-people upstream URL (identity pack); enables
  the Administration card/nav and the ``/admin/`` redirect, same
  semantics as ``--people-url``.
"""

import os
from pathlib import Path

from fastapi import FastAPI

from compendium.web.app import create_app, zim_metadata_from_dir, zim_names_from_dir


def _app_from_env() -> FastAPI:
    db = os.environ.get("ARCA_DB")
    if not db:
        raise RuntimeError(
            "compendium.web.dev requires the ARCA_DB environment variable "
            "(path to formulary.db); `python -m compendium.web --reload "
            "--db <path>` sets it for you"
        )
    zims_dir = os.environ.get("ARCA_ZIMS_DIR")
    curriculum = os.environ.get("ARCA_CURRICULUM")
    return create_app(
        Path(db),
        kiwix_base_url=os.environ.get("ARCA_KIWIX_URL", "http://localhost:8080"),
        zim_names=zim_names_from_dir(Path(zims_dir)) if zims_dir else None,
        zim_meta=zim_metadata_from_dir(Path(zims_dir)) if zims_dir else None,
        curriculum_path=Path(curriculum) if curriculum else None,
        university_url=os.environ.get("ARCA_UNIVERSITY_URL") or None,
        people_url=os.environ.get("ARCA_PEOPLE_URL") or None,
    )


app = _app_from_env()
