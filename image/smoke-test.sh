#!/usr/bin/env bash
# Smoke-test a running compendium appliance from any machine on the LAN.
#
# Usage: smoke-test.sh <host>
#   <host>  appliance hostname or IP, e.g. compendium.local or 192.168.1.50
#
# kiwix-serve binds localhost on the appliance; the hub's /content/ reverse
# proxy is the only reading path, so every content check below goes THROUGH
# the hub. Checks the hub home page, the drug search API, and one real
# Wikipedia article through the proxy (including the injected hub top bar).
# Exits non-zero if any check fails.
# Set HUB_PORT to override the port (e.g. 8081 for the x86 VM's localhost
# forward); the default matches the on-appliance layout.

set -uo pipefail

HOST="${1:-}"
if [[ -z "${HOST}" ]]; then
    echo "usage: $0 <host>   (e.g. compendium.local or 192.168.1.50)" >&2
    exit 2
fi

# Optional port override: the x86 VM (image/build-vm.sh) forwards the hub
# to 127.0.0.1:8081. The default is the on-appliance layout: hub on 80.
HUB_PORT="${HUB_PORT:-80}"

HUB_URL="http://${HOST}/"
API_URL="http://${HOST}/api/drugs?q=paracetamol"
ARTICLE_URL="http://${HOST}/content/wikipedia_en_medicine_maxi_2026-10/Paracetamol"
if [[ "${HUB_PORT}" != "80" ]]; then
    HUB_URL="http://${HOST}:${HUB_PORT}/"
    API_URL="http://${HOST}:${HUB_PORT}/api/drugs?q=paracetamol"
    ARTICLE_URL="http://${HOST}:${HUB_PORT}/content/wikipedia_en_medicine_maxi_2026-10/Paracetamol"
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

# The drug search API must answer AND actually find paracetamol.
if curl -fsS --max-time 20 "${API_URL}" | grep -qi paracetamol; then
    echo "ok    hub drug search API (paracetamol)"
else
    echo "FAIL  hub drug search API (paracetamol)  (${API_URL})" >&2
    failures=$((failures + 1))
fi

# One real Wikipedia article THROUGH the hub's /content/ proxy (kiwix-serve
# itself is localhost-bound and not reachable from here). kiwix-serve 3.x
# serves namespace-less paths: the article is "Paracetamol", not
# "A/Paracetamol".
if article="$(curl -fsS --max-time 20 "${ARTICLE_URL}")"; then
    echo "ok    wikipedia article via /content/ proxy (Paracetamol, en)"
    # The proxied page must carry the injected hub top bar — proof the
    # appliance serves the wrapped reading view, not bare kiwix HTML.
    if grep -q 'id="arca-topbar"' <<<"${article}"; then
        echo "ok    hub top bar injected into the proxied article"
    else
        echo "FAIL  hub top bar injected into the proxied article  (${ARTICLE_URL})" >&2
        failures=$((failures + 1))
    fi
else
    echo "FAIL  wikipedia article via /content/ proxy (Paracetamol, en)  (${ARTICLE_URL})" >&2
    failures=$((failures + 1))
fi

if ((failures > 0)); then
    echo "${failures} smoke check(s) FAILED" >&2
    exit 1
fi
echo "all smoke checks passed — the appliance is serving."