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

# --- Content-quality Task 5: offline link-audit crawl checks --------------
# Resolve one ocw_* and one borden_* ZIM name (plus the scraped-ZIM report
# pair) from the bundle's zims.json; the hub serves them at
# /content/<zim-name>/... . Older bundles without our generated ZIMs skip
# the crawl checks with a note instead of failing.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ZIMS_JSON="${ZIMS_JSON:-${SCRIPT_DIR}/../data/zims/zims.json}"

HUB_BASE="http://${HOST}"
if [[ "${HUB_PORT}" != "80" ]]; then
    HUB_BASE="${HUB_BASE}:${HUB_PORT}"
fi

# zim_name <prefix>: first "name" value in zims.json starting with it.
zim_name() {
    grep -oE "\"name\": *\"$1[^\"]*\"" "${ZIMS_JSON}" 2>/dev/null \
        | head -1 | sed -E 's/^"name": *"([^"]+)"$/\1/'
}

# crawl_check <label> <zim-name>: fetch the ZIM's index THROUGH the hub,
# assert it answers and carries zero absolute external href/src, then
# follow one relative chapter link and assert it answers too.
crawl_check() {
    local label="$1" zim="$2"
    local base="${HUB_BASE}/content/${zim}"
    local index_html
    if ! index_html="$(curl -fsS --max-time 20 "${base}/")"; then
        echo "FAIL  ${label} index via /content/ proxy  (${base}/)" >&2
        failures=$((failures + 1))
        return
    fi
    echo "ok    ${label} index via /content/ proxy (${zim})"
    local external
    external="$(grep -oE '(href|src)="http' <<<"${index_html}" | wc -l)"
    if [[ "${external}" == "0" ]]; then
        echo "ok    ${label} index has no external links"
    else
        echo "FAIL  ${label} index links the live internet (${external} external href/src)  (${base}/)" >&2
        failures=$((failures + 1))
    fi
    local chapter
    chapter="$(grep -oE 'href="[^"]+"' <<<"${index_html}" \
        | sed -e 's/^href="//' -e 's/"$//' \
        | grep -vE '^(https?:|//|#|mailto:)' | head -1)"
    if [[ -z "${chapter}" ]]; then
        echo "FAIL  ${label} index offers no chapter link to follow  (${base}/)" >&2
        failures=$((failures + 1))
    elif curl -fsS -o /dev/null --max-time 20 "${base}/${chapter}"; then
        echo "ok    ${label} chapter link reachable (${chapter})"
    else
        echo "FAIL  ${label} chapter link reachable (${chapter})  (${base}/${chapter})" >&2
        failures=$((failures + 1))
    fi
}

# report_external_links <label> <url>: scraped third-party ZIMs are
# report-only this wave — print the external-link count, never fail.
# Findings get their own triage.
report_external_links() {
    local label="$1" url="$2"
    local html
    if ! html="$(curl -fsS --max-time 20 "${url}")"; then
        echo "note  ${label} unreachable, external-link count skipped  (${url})"
        return
    fi
    local count
    count="$(grep -oE '(href|src)="http' <<<"${html}" | wc -l)"
    echo "note  ${label} external href/src count: ${count} (report-only)  (${url})"
}

if [[ ! -f "${ZIMS_JSON}" ]]; then
    echo "skip  link-audit crawl checks — zims.json not found at ${ZIMS_JSON}"
else
    # Generated ZIMs are named ocw_* / borden_*; a bundle without them
    # (older edition, or the pre-rebuild catalog whose only "borden" entry
    # is the scraped zimit source ZIM) skips with a note, never fails.
    OCW_ZIM="$(zim_name 'ocw_')"
    BORDEN_ZIM="$(zim_name 'borden_')"
    if [[ -n "${OCW_ZIM}" ]]; then
        crawl_check "OCW course" "${OCW_ZIM}"
    else
        echo "skip  OCW crawl check — no ocw_* ZIM in zims.json (older bundle)"
    fi
    if [[ -n "${BORDEN_ZIM}" ]]; then
        crawl_check "Borden book" "${BORDEN_ZIM}"
    else
        echo "skip  Borden crawl check — no borden_* ZIM in zims.json (older bundle)"
    fi
    WIKIPEDIA_ZIM="$(zim_name 'wikipedia_en_medicine')"
    WIKEM_ZIM="$(zim_name 'wikem_')"
    if [[ -n "${WIKIPEDIA_ZIM}" ]]; then
        report_external_links "scraped ZIM ${WIKIPEDIA_ZIM}" \
            "${HUB_BASE}/content/${WIKIPEDIA_ZIM}/Paracetamol"
    fi
    if [[ -n "${WIKEM_ZIM}" ]]; then
        report_external_links "scraped ZIM ${WIKEM_ZIM}" \
            "${HUB_BASE}/content/${WIKEM_ZIM}/"
    fi
fi

if ((failures > 0)); then
    echo "${failures} smoke check(s) FAILED" >&2
    exit 1
fi
echo "all smoke checks passed — the appliance is serving."