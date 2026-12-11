"""Entry point: ``python -m compendium.notify``.

Two modes, one per systemd unit:

- default: the HTTP API (``arca-notify.service``, port 8085);
- ``--dispatch``: the consumer loop claiming due rows and handing them
  to the channel consumers (``arca-notify-smtp.service``).

Port discipline: the default is 8085 — EXPLICITLY not 8083, which is
Kolibri's ZIP_CONTENT_PORT (Global Constraints, ports). The guard test
(tests/test_notify.py) pins this constant.

Identity presence is the installer's marker file
(``/etc/arca/identity-enabled``, written by the identity installer):
person addressing resolves through the channel table only when identity
is installed; free-form addressing always works either way. Explicit
``--identity-present`` / ``--no-identity`` override the marker (tests,
staging).
"""

import argparse
import logging
import sys
import time
from pathlib import Path

import uvicorn

from .app import create_app
from .consumers import dispatch_pending, load_config
from .queue import DEFAULT_QUEUE_DB, DispatchQueue

log = logging.getLogger("compendium.notify")

#: arca-notify binds 8085 — NOT 8083 (Kolibri's ZIP_CONTENT_PORT; see
#: Global Constraints). The guard test asserts both.
DEFAULT_PORT = 8085
DEFAULT_HOST = "0.0.0.0"

IDENTITY_MARKER = Path("/etc/arca/identity-enabled")
DEFAULT_CONFIG = Path("/etc/arca/notify.toml")


def dispatch_loop(queue_db_path, config, poll_seconds=5.0) -> int:
    """The arca-notify-smtp unit's main: claim due rows, dispatch, sleep."""
    queue = DispatchQueue(queue_db_path)
    log.info(
        "arca-notify dispatcher up: wan_relay=%s local_domains=%s",
        config.wan_relay,
        ", ".join(config.local_domains) or "(none — all domains external)",
    )
    try:
        while True:
            outcomes = dispatch_pending(queue, config)
            if outcomes:
                log.info("dispatch pass: %s", outcomes)
            time.sleep(poll_seconds)
    except KeyboardInterrupt:
        pass
    finally:
        queue.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="compendium.notify")
    parser.add_argument("--queue-db", type=Path,
                        default=Path(DEFAULT_QUEUE_DB),
                        help="the dispatch queue SQLite file "
                             f"(default: {DEFAULT_QUEUE_DB})")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="pack config toml (default: "
                             f"{DEFAULT_CONFIG}; absent file = defaults)")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--identity-present", dest="identity_present",
                        action="store_true", default=None,
                        help="person addressing on, regardless of the "
                             "identity marker")
    parser.add_argument("--no-identity", dest="identity_present",
                        action="store_false",
                        help="person addressing off (structured 422), "
                             "regardless of the identity marker")
    parser.add_argument("--dispatch", action="store_true",
                        help="run the consumer dispatch loop instead of "
                             "the HTTP API (arca-notify-smtp.service)")
    parser.add_argument("--poll-seconds", type=float, default=5.0)
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="arca-notify: %(levelname)s: %(message)s",
    )

    if args.identity_present is None:
        identity_present = IDENTITY_MARKER.exists()
    else:
        identity_present = args.identity_present

    config_path = args.config if args.config.exists() else None
    config = load_config(config_path)

    if args.dispatch:
        return dispatch_loop(args.queue_db, config,
                             poll_seconds=args.poll_seconds)

    app = create_app(args.queue_db, identity_present=identity_present)
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
