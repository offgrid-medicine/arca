# AGENTS.md — working in the ARCA repo

ARCA (Autonomous Resilient Care Appliance): an offline, bilingual (EN/ES)
medical library + training platform for statewide hospital continuity,
growing into a pack-based platform (university LMS, EMR, ERP, comms).
Private repo `offgrid-medicine/arca`.

## Read first (the project memory)

1. `docs/user-direction.md` — the owner's standing direction, dated.
2. `docs/superpowers/specs/` — approved designs (platform map, library,
   each wave). Specs are the binding authority inside a wave.
3. `.superpowers/sdd/<plan>/progress.md` — SDD ledgers: rulings, deferred
   findings, live obligations. Read the ledger before resuming any wave.
4. `docs/pilot-runbook.md` — appliance operations.

## Standing rules (owner-set, do not reopen)

- **No pirated content.** License gate is binding: `licenses.yaml`
  allowlist + per-source `license_note` evidence quotes. ND-licensed
  content ships byte-verbatim. Ambiguous → placeholder. Internet Archive /
  torrents are fine as *transport* for openly licensed content.
- **License filter before consumers** (W3-R4): non-redistributable nodes
  (e.g. Khan "Special Permissions" exercises) never reach any artifact.
- **Offline-first**: nothing may require internet at point of use; the
  library stays open (no login); tests never touch the network (conftest
  kill-switch); live fetches only in designated pipeline steps, cached,
  with sha256 pins backfilled into `manifest.yaml`.
- **Domain-agnostic base**: medical specifics live in packs/content, never
  in base services or `packs.py`.
- **64 GB** bounds the never-connected core image; bigger/lower-priority
  content is on-demand packs (see `docs/user-direction.md`).

## Toolchain

- `just check` = `uv run ruff check src tests` + `uv run pytest -q`.
  Ruff is ALWAYS scoped to `src tests` (never repo-wide; Markdown contains
  Python snippets). Conventional commits. uv for everything Python.
- `just pipeline` rebuilds content (cache-warm re-runs are cheap);
  `just vm-up` / `vm-stop` / `vm-ssh` / `urls` manage the preview VM
  (hub on http://127.0.0.1:8081). `image/smoke-test.sh` validates it.
- Git: push over SSH (repo-local `core.sshCommand` with `~/.ssh/riseup`).
  `gh` per-command: `export GH_TOKEN=$(gh auth token --user rhonda-rodododo)`;
  NEVER `gh auth switch` (other sessions share the host).
- `main` is checked out in the primary worktree; in `.worktrees/pilot-bundle`
  branch from `origin/main`, never `git checkout main`.

## Process

Waves run brainstorm → spec (`docs/superpowers/specs/`) → plan
(`docs/superpowers/plans/`) → subagent-driven development (fresh
implementer + reviewer per task, fix loops, final whole-branch review) →
PR. The owner may authorize merging wave PRs directly (current standing:
yes, 2026-12-06). New user asks that outlive a wave go into
`docs/user-direction.md` the moment they arrive.
