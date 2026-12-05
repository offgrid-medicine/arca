#!/usr/bin/env bash
# Smoke-test a running compendium appliance from any machine on the LAN.
#
# Usage: smoke-test.sh <host>
#   <host>  appliance hostname or IP, e.g. compendium.local or 192.168.1.50
#
# Checks the hub (port 80) and kiwix-serve (port 8080), including one real
# Wikipedia article. Exits non-zero if any check fails.
# Set HUB_PORT / KIWIX_PORT to override the ports (e.g. for the x86 VM's
# localhost forwards); the defaults match the on-appliance layout.

set -uo pipefail

HOST="${1:-}"
if [[ -z "${HOST}" ]]; then
    echo "usage: $0 <host>   (e.g. compendium.local or 192.168.1.50)" >&2
    exit 2
fi

# Optional port overrides: the x86 VM (image/build-vm.sh) forwards the hub
# and kiwix-serve to different localhost ports (8081/8080). Defaults are the
# on-appliance layout: hub on 80, kiwix-serve on 8080.
HUB_PORT="${HUB_PORT:-80}"
KIWIX_PORT="${KIWIX_PORT:-8080}"

HUB_URL="http://${HOST}/"
KIWIX_URL="http://${HOST}:8080/"
KIWIX_VIEWER_URL="http://${HOST}:8080/viewer"
ARTICLE_URL="http://${HOST}:8080/content/wikipedia_en_medicine_maxi_2026-10/Paracetamol"
API_URL="http://${HOST}/api/drugs?q=paracetamol"
if [[ "${HUB_PORT}" != "80" ]]; then
    HUB_URL="http://${HOST}:${HUB_PORT}/"
    API_URL="http://${HOST}:${HUB_PORT}/api/drugs?q=paracetamol"
fi
if [[ "${KIWIX_PORT}" != "8080" ]]; then
    KIWIX_URL="http://${HOST}:${KIWIX_PORT}/"
    KIWIX_VIEWER_URL="http://${HOST}:${KIWIX_PORT}/viewer"
    ARTICLE_URL="http://${HOST}:${KIWIX_PORT}/content/wikipedia_en_medicine_maxi_2026-10/Paracetamol"
fi

failures=0

check() {
    local label="$1" url="$2"
    if curl -fsS -o /dev/null --max-time 20 "${url}"; then
        echo "ok    ${label}"
    else
        echo "FAIL  ${label}  (${url})" >&2
        failures=$((failures + 1))
    fi
}

check "hub home page (port ${HUB_PORT})" "${HUB_URL}"
check "kiwix home page (port ${KIWIX_PORT})" "${KIWIX_URL}"
# The hub's encyclopedia cards link to /viewer#<zimname>; prove the viewer
# page itself exists (the fragment is resolved client-side).
check "kiwix viewer page (hub link target)" "${KIWIX_VIEWER_URL}"
check "wikipedia article (Paracetamol, en)" "${ARTICLE_URL}"

# The drug search API must answer AND actually find paracetamol.
if curl -fsS --max-time 20 "${API_URL}" | grep -qi paracetamol; then
    echo "ok    hub drug search API (paracetamol)"
else
    echo "FAIL  hub drug search API (paracetamol)  (${API_URL})" >&2
    failures=$((failures + 1))
fi

if ((failures > 0)); then
    echo "${failures} smoke check(s) FAILED" >&2
    exit 1
fi
echo "all smoke checks passed — the appliance is serving."
