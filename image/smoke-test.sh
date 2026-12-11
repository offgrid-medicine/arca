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

# resolve_href <effective-url> <href>: resolve a document-relative href
# against the URL the page was actually served from (redirects change it —
# the hub 302s /content/<zim>/ to that ZIM's index article path, and the
# pages' hrefs like ../I/chapter.pdf are relative to THAT). Pure bash:
# merge per RFC 3986 (drop the effective path's last segment, append the
# href), then collapse ./ and ../ segments. Spaces are percent-encoded
# (chapter filenames contain them; raw spaces make curl reject the URL).
resolve_href() {
    local effective="$1" href="$2"
    local proto="${effective%%://*}://"
    local after="${effective#*://}"
    local hostport="${after%%/*}"
    local path="/${after#*/}"
    path="${path%%[?#]*}"
    local merged
    if [[ "${href}" == /* ]]; then
        merged="${href}"
    else
        merged="${path%/*}/${href}"
    fi
    local -a out=()
    local seg
    set -f
    local IFS='/'
    for seg in ${merged}; do
        case "${seg}" in
            ''|'.') ;;
            '..') ((${#out[@]} > 0)) && out=("${out[@]:0:${#out[@]}-1}") ;;
            *) out+=("${seg}") ;;
        esac
    done
    set +f
    local joined
    joined="$(IFS=/; echo "${out[*]}")"
    echo "${proto}${hostport}/${joined}" | sed 's/ /%20/g'
}

# crawl_check <label> <zim-name>: fetch the ZIM's index THROUGH the hub
# (following redirects — the hub 302s the bare /content/<zim>/ path),
# assert it answers with a non-empty HTML body and zero absolute external
# href/src, then follow one document-relative chapter link (resolved
# against the post-redirect effective URL) and assert it answers too.
crawl_check() {
    local label="$1" zim="$2"
    local base="${HUB_BASE}/content/${zim}"
    local fetched index_html effective
    if ! fetched="$(curl -fsSL --max-time 20 -w $'\n%{url_effective}' "${base}/")"; then
        echo "FAIL  ${label} index via /content/ proxy  (${base}/)" >&2
        failures=$((failures + 1))
        return
    fi
    effective="${fetched##*$'\n'}"
    index_html="${fetched%$'\n'*}"
    echo "ok    ${label} index via /content/ proxy (${zim})"
    # Non-vacuous guard: a redirect or proxy bug must not let the link
    # checks below pass on an empty or non-HTML body.
    if [[ "${index_html}" != *"<"* ]]; then
        echo "FAIL  ${label} index body empty or non-HTML — link checks would be vacuous  (${effective})" >&2
        failures=$((failures + 1))
        return
    fi
    local external
    external="$(grep -oE '(href|src)="http' <<<"${index_html}" | wc -l)"
    if [[ "${external}" == "0" ]]; then
        echo "ok    ${label} index has no external links"
    else
        echo "FAIL  ${label} index links the live internet (${external} external href/src)  (${effective})" >&2
        failures=$((failures + 1))
    fi
    # The chapter link is the first DOCUMENT-relative href (not http, //,
    # fragment, mailto — and not root-relative: those are hub chrome like
    # the top bar's /search, not ZIM content).
    local chapter chapter_url
    chapter="$(grep -oE 'href="[^"]+"' <<<"${index_html}" \
        | sed -e 's/^href="//' -e 's/"$//' \
        | grep -vE '^(https?:|//|#|mailto:|/)' | head -1)"
    if [[ -z "${chapter}" ]]; then
        echo "FAIL  ${label} index offers no chapter link to follow  (${effective})" >&2
        failures=$((failures + 1))
        return
    fi
    chapter_url="$(resolve_href "${effective}" "${chapter}")"
    if curl -fsSL -o /dev/null --max-time 20 "${chapter_url}"; then
        echo "ok    ${label} chapter link reachable (${chapter})"
    else
        echo "FAIL  ${label} chapter link reachable (${chapter})  (${chapter_url})" >&2
        failures=$((failures + 1))
    fi
}

# report_external_links <label> <url>: scraped third-party ZIMs are
# report-only this wave — print the external-link count, never fail.
# Findings get their own triage.
report_external_links() {
    local label="$1" url="$2"
    local html
    if ! html="$(curl -fsSL --max-time 20 "${url}")" || [[ "${html}" != *"<"* ]]; then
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

# --- University pack: Kolibri checks (skip-with-note on older bundles) -----
# The hub renders the University card (a /learn/ link) only when the
# appliance enables the pack; a bundle without it skips these checks with
# a note, never fails — the same guard style as the crawl checks above.
# Kolibri binds the guest LAN on :8082 (the Task 5 spike's port fallback);
# the x86 VM forwards it to 127.0.0.1:8082 like the hub's 8081.
KOLIBRI_PORT="${KOLIBRI_PORT:-8082}"
KOLIBRI_BASE="http://${HOST}:${KOLIBRI_PORT}"

hub_home="$(curl -fsS --max-time 20 "${HUB_BASE}/" 2>/dev/null || true)"
if [[ "${hub_home}" != *'href="/learn/"'* ]]; then
    echo "skip  university checks — hub renders no University card (bundle without the university pack)"
else
    echo "ok    university card on the hub home page (/learn/ link)"

    # The library stays OPEN (no login on hub routes) — pinned globally.
    check "hub library page open, no login" "${HUB_BASE}/library"

    # /learn/ is a 302 to Kolibri on the request host's :8082.
    learn_code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "${HUB_BASE}/learn/")"
    if [[ "${learn_code}" == "302" ]]; then
        echo "ok    /learn/ redirects to Kolibri (302)"
    else
        echo "FAIL  /learn/ redirects to Kolibri (302) — got ${learn_code}  (${HUB_BASE}/learn/)" >&2
        failures=$((failures + 1))
    fi

    # Kolibri itself: the root redirects anonymous users to the login
    # page; following it must land on a 200 Kolibri page. That proves the
    # service is active AND that the device is provisioned (an
    # unprovisioned device serves the first-run setup wizard instead —
    # whose page would not carry the auth flow marker).
    #
    # A BARE appliance (a supported shape) enables the university pack flag
    # but ships no Kolibri service at all — the port refuses connections.
    # Same posture as the borden/ocw guards above: skip with a note, never
    # fail. A reachable-but-broken Kolibri still fails the check below.
    if ! curl -s -o /dev/null --max-time 10 "${KOLIBRI_BASE}/"; then
        echo "skip  kolibri checks — :${KOLIBRI_PORT} unreachable (bare appliance ships no university service)"
    elif kolibri_page="$(curl -fsSL --max-time 20 "${KOLIBRI_BASE}/")" &&
        grep -qi 'kolibri' <<<"${kolibri_page}" &&
        grep -q '/auth/' <<<"${kolibri_page}"; then
        echo "ok    kolibri answers on :${KOLIBRI_PORT} (login page, no default credentials)"
    else
        echo "FAIL  kolibri login page via :${KOLIBRI_PORT}  (${KOLIBRI_BASE}/)" >&2
        failures=$((failures + 1))
    fi

    # Kolibri OIDC federation (identity wave): the SSO entry point must
    # redirect to Kanidm. A 404 means the university pack runs without the
    # OIDC wiring (no identity pack / no site_domain — a supported shape):
    # skip with a note; reachable-but-wrong still FAILs.
    oidc_code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "${KOLIBRI_BASE}/oidcauthenticate/")"
    if [[ "${oidc_code}" == "302" ]]; then
        echo "ok    kolibri SSO entry redirects to kanidm (/oidcauthenticate/ 302)"
    elif [[ "${oidc_code}" == "404" ]]; then
        echo "skip  kolibri OIDC not wired on this appliance (/oidcauthenticate/ -> 404)"
    else
        echo "FAIL  kolibri /oidcauthenticate/ must redirect to kanidm (302) — got ${oidc_code}  (${KOLIBRI_BASE}/oidcauthenticate/)" >&2
        failures=$((failures + 1))
    fi
fi

# --- Identity + notify packs: kanidm / people / notify checks (Task 7) -----
# Guarded like the university block: the hub renders an Administration
# card (an /admin/ link) only when the identity pack is enabled; a bundle
# without it skips these checks with a note, never fails. Port overrides
# mirror the x86 VM's localhost forwards (KANIDM_PORT=8443 is also the
# on-appliance layout; PEOPLE_PORT=8084 / NOTIFY_PORT=8085 are the pack
# ports everywhere).
KANIDM_PORT="${KANIDM_PORT:-8443}"
PEOPLE_PORT="${PEOPLE_PORT:-8084}"
NOTIFY_PORT="${NOTIFY_PORT:-8085}"

if [[ "${hub_home}" != *'href="/admin/"'* ]]; then
    echo "skip  identity/notify checks — hub renders no Administration card (bundle without the identity pack)"
else
    echo "ok    administration card on the hub home page (/admin/ link)"

    # /admin/ is a 302 to arca-people on the request host's :8084, the
    # same redirect shape as /learn/.
    admin_code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "${HUB_BASE}/admin/")"
    if [[ "${admin_code}" == "302" ]]; then
        echo "ok    /admin/ redirects to arca-people (302)"
    else
        echo "FAIL  /admin/ redirects to arca-people (302) — got ${admin_code}  (${HUB_BASE}/admin/)" >&2
        failures=$((failures + 1))
    fi

    # Kanidm active: the arca-people client's OIDC public keys must
    # answer. The cert is the per-site CA's leaf (deployer trust ceremony
    # — the runbook), so this check pins the JSON body, not the PKI: -k
    # plus a "kty" requirement. Unreachable skips with a note (a smoke
    # host off the appliance network), reachable-but-broken FAILs.
    if ! curl -sk -o /dev/null --max-time 10 "https://${HOST}:${KANIDM_PORT}/" 2>/dev/null; then
        echo "skip  kanidm checks — :${KANIDM_PORT} unreachable (smoke host cannot reach the IdP)"
    elif jwks="$(curl -fsSk --max-time 20 "https://${HOST}:${KANIDM_PORT}/oauth2/openid/arca-people/public_key.jwk")" &&
        grep -q '"kty"' <<<"${jwks}"; then
        echo "ok    kanidm answers on :${KANIDM_PORT} (arca-people OIDC public keys)"
    else
        echo "FAIL  kanidm arca-people OIDC public keys via :${KANIDM_PORT}  (https://${HOST}:${KANIDM_PORT}/oauth2/openid/arca-people/public_key.jwk)" >&2
        failures=$((failures + 1))
    fi

    # arca-people OIDC front door: an unauthenticated GET must 302 to
    # Kanidm's authorize endpoint — /ui/oauth2 with this client's id
    # (kanidm 1.12.2 layout, Task 7 live verify) — and must NEVER render
    # admin HTML (Review Focus 3).
    people_url="http://${HOST}:${PEOPLE_PORT}/"
    people_code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "${people_url}")"
    people_location="$(curl -s -o /dev/null -w '%{redirect_url}' --max-time 20 "${people_url}")"
    if [[ "${people_code}" == "302" &&
        "${people_location}" == *"/ui/oauth2"* &&
        "${people_location}" == *"client_id=arca-people"* ]]; then
        echo "ok    arca-people unauthenticated GET 302s to kanidm authorize (never admin HTML)"
    else
        echo "FAIL  arca-people unauthenticated GET must 302 to kanidm authorize — got ${people_code} -> ${people_location}  (${people_url})" >&2
        failures=$((failures + 1))
    fi

    # arca-notify health: the /send API answers and knows whether the
    # identity pack is present. (No /send POST here: a smoke run must not
    # enqueue real mail.)
    if notify_health="$(curl -fsS --max-time 20 "http://${HOST}:${NOTIFY_PORT}/healthz" 2>/dev/null)" &&
        grep -q '"status": *"ok"' <<<"${notify_health}"; then
        echo "ok    arca-notify /healthz on :${NOTIFY_PORT} (${notify_health})"
    else
        echo "FAIL  arca-notify /healthz on :${NOTIFY_PORT}  (http://${HOST}:${NOTIFY_PORT}/healthz)" >&2
        failures=$((failures + 1))
    fi
fi

if ((failures > 0)); then
    echo "${failures} smoke check(s) FAILED" >&2
    exit 1
fi
echo "all smoke checks passed — the appliance is serving."