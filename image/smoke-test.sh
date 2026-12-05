#!/usr/bin/env bash
# Smoke-test a running compendium appliance from any machine on the LAN.
#
# Usage: smoke-test.sh <host>
#   <host>  appliance hostname or IP, e.g. compendium.local or 192.168.1.50
#
# Checks the hub (port 80) and kiwix-serve (port 8080), including one real
# Wikipedia article. Exits non-zero if any check fails.

set -uo pipefail

HOST="${1:-}"
if [[ -z "${HOST}" ]]; then
    echo "usage: $0 <host>   (e.g. compendium.local or 192.168.1.50)" >&2
    exit 2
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

check "hub home page (port 80)" "http://${HOST}/"
check "kiwix home page (port 8080)" "http://${HOST}:8080/"
# The hub's encyclopedia cards link to /viewer#<zimname>; prove the viewer
# page itself exists (the fragment is resolved client-side).
check "kiwix viewer page (hub link target)" "http://${HOST}:8080/viewer"
check "wikipedia article (Paracetamol, en)" \
    "http://${HOST}:8080/content/wikipedia_en_medicine_maxi_2026-10/Paracetamol"

# The drug search API must answer AND actually find paracetamol.
api_url="http://${HOST}/api/drugs?q=paracetamol"
if curl -fsS --max-time 20 "${api_url}" | grep -qi paracetamol; then
    echo "ok    hub drug search API (paracetamol)"
else
    echo "FAIL  hub drug search API (paracetamol)  (${api_url})" >&2
    failures=$((failures + 1))
fi

if ((failures > 0)); then
    echo "${failures} smoke check(s) FAILED" >&2
    exit 1
fi
echo "all smoke checks passed — the appliance is serving."
