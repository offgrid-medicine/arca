#!/usr/bin/env python3
"""Drive `kanidm login` through a pty for non-interactive bootstrap.

Usage: kanidm-login-pty.py <password-file> -- <kanidm argv...>

The kanidm CLI reads the account password from a TTY prompt and fails on
piped stdin ("Failed to create password prompt — not a terminal"), so the
installer's bootstrap cannot simply pipe the recovered admin password in.
This std-lib-only driver forks the CLI under a pty and answers the
password prompt from the credential file, exiting with the child's status.

Robustness (learned live against kanidm 1.12.2, Task 6):
- ECHO is disabled on the pty slave BEFORE exec, so the password can
  never be echoed into logs even if the write wins the race against the
  prompt library's own echo-off.
- The password is written only after the prompt output has been quiet
  for a moment (the prompt library redraws "Enter password:" with the
  "[hidden]" tag; writing into the first draw races its input reset and
  hangs the login).
- If a second password prompt appears (input was consumed by the first
  draw's reset), the password is sent once more.

The password file is the installer's credential format — a single
`password: <value>` line (see install-identity.sh) — or a bare password
line. std-lib only (no pexpect in the appliance); `util-linux script`
was tried first and hangs at this prompt — this driver is the
live-verified way.
"""
import os
import pty
import select
import sys
import termios
import time


def read_password(pw_file: str) -> str:
    with open(pw_file, encoding="utf-8") as fh:
        # Accept either a bare password line or the installer's
        # "password: <value>" credential-file format.
        password = fh.readline().strip()
        if password.startswith("password:"):
            password = password.split(":", 1)[1].strip()
        return password


def prompt_ends(text: str) -> bool:
    stripped = text.rstrip().rstrip("\x1b[?25l\x1b[?25h").rstrip()
    # dialoguer's first draw ends with ":"; its echo-off redraw ends with
    # the "[hidden]" tag. Either means a password prompt is on screen.
    return stripped.endswith(":") or stripped.endswith("[hidden]")


def main() -> int:
    pw_file, argv = sys.argv[1], sys.argv[3:]
    password = read_password(pw_file)
    pid, fd = pty.fork()
    if pid == 0:  # child: argv[0] is the program
        os.execvp(argv[0], argv)
    # The password must never echo into captured output: disable echo on
    # the pty before the child draws its prompt (it re-disables echo
    # itself; this closes the race window where an early answer shows).
    try:
        attrs = termios.tcgetattr(fd)
        attrs[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except termios.error:
        pass
    sends = 0
    pending = b""
    quiet_since = None
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            r, _, _ = select.select([fd], [], [], 0.1)
        except (OSError, ValueError):
            break
        if not r:
            # No output: let a detected prompt settle, then answer it.
            if quiet_since is not None and time.monotonic() - quiet_since > 0.5:
                os.write(fd, password.encode() + b"\r")
                sends += 1
                quiet_since = None
                pending = b""
                if sends > 2:
                    break  # prompt keeps reappearing — give up
            continue
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break  # child closed the pty
        if not chunk:
            break
        sys.stdout.buffer.write(chunk)
        sys.stdout.buffer.flush()
        quiet_since = None
        pending = (pending + chunk)[-4096:]
        text = pending.decode("utf-8", errors="replace")
        if prompt_ends(text) and quiet_since is None:
            # Wait for the prompt draw to settle before answering; a
            # second prompt after our answer (draw reset discarded the
            # input) re-arms exactly the same way.
            quiet_since = time.monotonic()
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status)


if __name__ == "__main__":
    sys.exit(main())
