# ARCA — common workflows. Run `just --list` to see everything.
# All recipes run from the repo root; uv manages the Python env.

default:
    @just --list

# --- quality ---

# Run the test suite (network is kill-switched in tests)
test:
    uv run pytest -q

# Lint (scoped to src tests — NEVER repo-wide, Markdown contains Python)
lint:
    uv run ruff check src tests

# Format (scoped)
fmt:
    uv run ruff format src tests

# Lint + tests, the pre-commit gate
check: lint test

# --- content pipeline ---

# Full pipeline run (network; caches make re-runs cheap)
pipeline:
    uv run python -m compendium.pipeline

# Rebuild artifacts from cache only, no network
pipeline-offline:
    uv run python -m compendium.pipeline --skip-fetch

# --- hub ---

# Dev hub on :8090 with live reload, against worktree data/ + the VM's
# kiwix upstream (template/CSS edits restart the server sub-second)
dev:
    uv run python -m compendium.web --db data/formulary.db --port 8090 \
        --host 127.0.0.1 --zims-dir data/zims \
        --kiwix-base-url http://127.0.0.1:8080 --reload

# --- VM appliance ---

# Build (idempotent) and boot the preview VM
vm-up:
    image/build-vm.sh

# Shut the preview VM down
vm-stop:
    image/build-vm.sh --stop

# SSH into the running VM
vm-ssh:
    ssh -i data/vm/ssh_key -p 2222 -o StrictHostKeyChecking=accept-new \
        -o UserKnownHostsFile=data/vm/known_hosts arca@127.0.0.1

# Print the preview URLs
urls:
    @echo "hub:   http://127.0.0.1:8081"
    @echo "kiwix: http://127.0.0.1:8080"
    @echo "kolibri: http://127.0.0.1:8082"
    @echo "people: http://127.0.0.1:8084 (kanidm OIDC; browse via the site domain)"
    @echo "notify: http://127.0.0.1:8085 (/send API)"
    @echo "kanidm: https://127.0.0.1:8443 (curl --resolve <site-domain>:8443:127.0.0.1)"
    @echo "guest smtp (LAN ingress): 127.0.0.1:8025"
    @echo "dev:   http://127.0.0.1:8090 (just dev)"
