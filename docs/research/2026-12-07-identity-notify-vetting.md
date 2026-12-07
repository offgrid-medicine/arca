# Identity & Notify vetting — 2026-12-07

Research for the ARCA platform spec (`docs/superpowers/specs/2026-12-06-arca-platform-design.md`,
sections "Identity" and "Notify"). **This is research, not a decision** — it feeds a
future brainstorm → spec cycle. Keycloak already ruled out as too heavy. All web
sources accessed 2026-12-07.

## Requirements recap (from the spec)

- Per-site IdP on every appliance; **lean and resilient is THE selection criterion**.
- Pi-class floor (Tier 2 target: mini-PC 16 GB, but leaner is better).
- Offline-first: zero WAN at point of use.
- One login across authenticated packs — OIDC preferred, LDAP fallback.
- Federation between sites optional: LAN/WAN when links exist, **signed credential
  bundles by sneakernet** otherwise.
- Scope: system packs + LMS accounts only; library stays open.
- Kolibri (university pack) has its own accounts today — note federation paths.
- Notify: one local API `send(to, message, urgency)`; LAN SMTP first; GSM-modem SMS
  and Meshtastic later; EMR appointment reminders are the forcing use case.

## 1. IdP candidates

### Comparison table

| | **Kanidm** | **Authelia** | **LLDAP** |
|---|---|---|---|
| License | MPL-2.0 | Apache-2.0 | GPL-3.0 |
| Language / runtime | Rust, single binary, embedded DB (no external DB) | Go, single binary; needs external user backend + SQLite/postgres for state | Rust, single binary, embedded SQLite (MySQL/Postgres optional) |
| RAM footprint | "One Rust process" — no official number published; community consensus is tens of MB, runs fine on Pi (verify on hardware) | "<20 MB compressed container, observed memory normally under 30 MB" (official site); ~25 MB steady state reported | ~2 MiB RSS observed; ~4 MB binary |
| OIDC provider | Yes — first-class, OAuth2/OIDC with PKCE enforced, ES256 default | Yes — **OpenID Certified** (Basic/Implicit/Hybrid/Form Post/Config OP, May 2025) | **No** |
| LDAP | Built-in **read-only LDAPS** gateway (port 3636, TLS-only); no write, no plain LDAP | None itself — is an LDAP *client*; needs an external directory (file backend or LDAP such as LLDAP) | Yes — full read/write LDAP; that is its whole job |
| User-mgmt UX (clinic admin, no CLI) | **Gap.** Admin is CLI-first (`kanidm` CLI over HTTPS API); web UI is self-service only (credential-reset links with QR codes are excellent for enrolment) | **Gap alone.** No admin UI; users live in a YAML file or external LDAP. Password-reset portal exists for end users | **Yes.** Small web UI for users/groups/passwords + GraphQL API |
| Backup / restore | Built-in **online backup** (scheduled JSON dumps, versioned, stdout supported since 1.9) + `kanidmd database backup/restore`; restore must match version | Trivial: config + `users_database.yml` + SQLite storage file are plain files | Copy SQLite file **plus the `key_seed` secret** — restore fails to start without the matching seed (documented gotcha) |
| Maintenance health | Very active: 1.9.0 (2026-02) → 1.12.0 (2026-11-01), 1.12.1 current; responsive security process (CVE-2026-46689 SCIM DoS patched in 1.10.4/1.10.5); maintainer employed by SUSE; ~5k+ stars | Very active: v4.39.2x line through late 2026; ~28k stars; OpenID certification shows process maturity | Maintained but slower cadence: v0.6.3 (2026-04); ~6.5k stars; single-lead project |
| ARM64 | Yes — multiarch containers, aarch64 packages (openSUSE OBS, community PPA amd64+arm64) | Yes — official .deb for amd64/arm64/armhf | Yes — arm64 debs and images in releases |
| Offline-suitability | No phone-home, no licensing. TLS is **mandatory** (even behind a proxy) — appliance needs a local CA or per-site cert story. Passkeys are bound to `domain`/`origin`: the site identity name must be chosen once and kept | No phone-home. Note: since v4.39.7 binaries require GLIBC ≥ 2.34 — fine on Debian 12 (2.36), rules out older bases | No phone-home |
| Debian 12 packaging | Official container (documented route); **community PPA** debs (stable + nightly, community-supported); no package in Debian proper; SUSE packages exist | **Strongest:** official .deb + apt repo (apt.authelia.com) + containers | Official .deb in GitHub releases + container |
| Federation primitives | Built-in server **replication** (multi-node, for HA); JSON backup/restore; SCIM support present; credential-reset tokens | None built in (stateless-ish; directory is the state → federate at the LLDAP/LDAP layer) | None built in; GraphQL API + CLI export possible |
| Kolibri federation path | Kolibri's official [`kolibri-oidc-client-plugin`](https://github.com/learningequality/kolibri-oidc-client-plugin) lets Kolibri authenticate against any OIDC provider — same path for all three (via whichever OIDC IdP fronts the site). Plugin maturity is unproven (community posts show config friction); must be prototyped | Same (Authelia as the OIDC provider) | Not directly (no OIDC); via Authelia in front |

### Evidence quotes

**Kanidm**

- "Kanidm is a single Rust binary with an embedded database. It provides OAuth2 and
  OpenID Connect for modern web apps, a read-only LDAPS interface for older apps,
  passkeys, TOTP … The trade-off is that administration is mainly through a
  command-line tool rather than a web interface."
  — [Big Iron, 2026-09-28](https://www.bigiron.cc/guides/kanidm-on-debian-an-identity-server-with-passkeys-and-ldap-in-one-binary)
- "Some apps only speak LDAP. Kanidm provides a **read-only LDAPS** interface on port
  3636. There's no plain LDAP and no StartTLS … clients can search and bind, but
  can't write." — same source.
- "Use the built-in online backup … which writes a JSON backup on schedule and keeps
  a number of versions." / "Restore with the same version that made the backup."
  — same source.
- "v1.12.0 landed 2026-11-01 with self-service signup, AES-256-GCM token encryption
  and documented key rotation." — [AI Automation Library bookmarks, 2026-11](https://library.mikesailab.com/library/News/Bookmarks/Security-Toolkit/security-toolkit-all-bookmarks)
- "1.9.0 Release Highlights … Add the ability to backup via stdout." —
  [RELEASE_NOTES.md](https://github.com/kanidm/kanidm/blob/master/RELEASE_NOTES.md) (2026-02-11)
- CVE-2026-46689 (unauthenticated SCIM-filter stack-exhaustion DoS) — patched in
  1.10.4/1.10.5 with public advisories: [imfht CVE detail](https://cve.imfht.com/detail/CVE-2026-46689?lang=en),
  [Proxmox helper-scripts changelog](https://community-scripts.org/scripts/kanidm?from).
  Shows both an attack-surface reality (SCIM parser) and a healthy response cadence.
- "Debian doesn't package the Kanidm server; the project publishes an official
  container image and its own packages." — Big Iron (above). Community PPA:
  [kanidm PPA docs](https://kanidm.github.io/kanidm/master/packaging/ppa_packages.html)
  ("community-supported effort, rather than by the core Kanidm project").
- License MPL-2.0: [Alpine package index](https://pkgs.alpinelinux.org/package/edge/testing/x86_64/kanidm).
- aarch64 artifacts: [openSUSE OBS mirror listing](https://tumbleweed.opensuse.org/download/repositories/home:/firstyear:/kanidm/15.6/aarch64/kanidm-unixd-clients-1.12.0~dev~git1.8b9f73370-lp156.1.1.aarch64.rpm.mirrorlist).
- "Kanidm also supports replication between servers for high availability." — Big Iron.

**Authelia**

- "With a compressed container size smaller than 20 megabytes and observed memory
  usage normally under 30 megabytes, it's one of the most lightweight solutions."
  — [authelia.com](https://www.authelia.com/); ~25 MB steady state corroborated in
  [GitHub discussion #5939](https://github.com/authelia/authelia/discussions/5939).
- "Authelia is now OpenID Certified for the Basic OP, Implicit OP, Hybrid OP,
  Form Post OP, and Config OP profiles of the OpenID Connect 1.0 [spec]."
  — [Authelia blog, 2025-05-18](https://www.authelia.com/blog/we-are-now-openid-certified/)
- "Authelia supports defining user information for authentication in a local file or
  retrieving it from an external LDAP server." — [Zenn getting-started](https://zenn.dev/zenogawa/articles/try_authelia?locale=en);
  "It has no user database of its own worth running in production, so it needs a
  directory behind it." — [ComputingForGeeks, 2026-10](https://computingforgeeks.com/install-authelia-lldap-docker-compose/)
- Packaging: "Version 4.39.25 offers Linux archives for x86 64, ARM and ARM64, with
  Debian packages for amd64, arm64 and armhf." — [Korben, 2026-09-10](https://korben.info/en/download/authelia/);
  apt repo live at [apt.authelia.com](https://apt.authelia.com/stable/debian/packages/authelia/releases/4.38.0-1/files/authelia_4.38.0-1_arm64.deb/).
- GLIBC ≥ 2.34 since v4.39.7: [issue #11613](https://github.com/authelia/authelia/issues/11613) — fine on Debian 12.
- License Apache-2.0: [zituoguan software index](https://zituoguan.com/tags/%E8%BA%AB%E4%BB%BD%E7%AE%A1%E7%90%86---%E5%8D%95%E7%82%B9%E7%99%BB%E5%BD%95%EF%BC%88sso%EF%BC%89).

**LLDAP**

- "lldap is a light LDAP server … the latest is v0.6.3 (30 Apr 2026)."
  — [KipFound](https://kipfound.com/p/lldap/); "GPL-3.0 … 6.5k stars … Rust"
  — [awesome-sysadmin tracking](https://www.trackawesomelist.com/awesome-foss/awesome-sysadmin/).
- "LLDAP is that directory. It speaks LDAP, has a small web UI for users and groups,
  and used about 2 MiB of RAM on our host." — [ComputingForGeeks, 2026-10](https://computingforgeeks.com/install-authelia-lldap-docker-compose/)
- Restore gotcha: "Mit falschem Schlüssel-Seed startet der Server nach einem Restore
  nicht mehr" (with the wrong key seed the server won't start after a restore).
  — [s-edv.com, 2026-10](https://s-edv.com/anleitungen/lldap-docker-compose-ldap-benutzerverwaltung)
- Feature set (web UI, GraphQL, SQLite/MySQL/Postgres, custom attributes):
  [wuzao index](https://www.wuzao.com/projects/?language=Rust&page=12).

**Kolibri**

- Official plugin exists: [learningequality/kolibri-oidc-client-plugin](https://github.com/learningequality/kolibri-oidc-client-plugin)
  — "provides Kolibri users with the ability to authenticate against an OpenID
  provider" (repo active as of 2026-07). Kolibri also ships an OIDC *provider*
  plugin ([kolibri-oidc-provider-plugin](https://github.com/learningequality/kolibri/tree/develop/python_packages/kolibri-oidc-provider-plugin)).
  Real-world friction noted: [community thread, 2026-07](https://community.learningequality.org/t/complete-oidc-openid-connect-sso-configuration-setup-for-kolibri/4011).
  So: **Kolibri federation is possible with any OIDC IdP via an official plugin, but
  it is not the polished default path** — learner accounts/progress mapping needs a
  prototype before the university pack commits to it.

## 2. Recommendation (research position, not a decision)

**Recommend Kanidm; runner-up Authelia+LLDAP.**

Rationale against the stated criterion (lean **and resilient**):

- Kanidm is the only candidate that is simultaneously a real OIDC IdP *and* an LDAP
  source *and* a single self-contained artifact with a built-in, scheduled,
  versioned backup format — the exact properties an offline appliance wants. Its
  release cadence and security-response record in 2026 are the strongest of the
  three. Its LDAP being read-only is acceptable: the spec's LDAP is a *fallback
  auth* path for packs, not a directory-writing API.
- The **decisive trade-off**: Kanidm's admin UX is CLI-first, and the requirement
  says a clinic admin must be able to add a user without a CLI. Authelia+LLDAP
  solves that out of the box (LLDAP's web UI) but costs two services to keep in
  lockstep, a second backup story (LLDAP SQLite + key_seed), and GPL-3.0 in the
  stack. Kanidm has an HTTPS API (OpenAPI-generated Python client since 1.9) and
  SCIM, so ARCA can ship a thin "people" page in the appliance UI that wraps
  person/group creation and emits credential-reset links/QR codes — work we control,
  in our Python discipline, versus operational complexity we don't.
- Kanidm's mandatory-TLS and domain-binding (passkeys bound to `domain`/`origin`)
  are real appliance-design constraints, not blockers: they force the per-site
  naming/CA story to be decided in the identity-pack spec (e.g. a fixed
  `idm.arca.local`-style name plus appliance CA, or site-code-derived names).

**Open question that could flip it:** if the brainstorm decides the admin wrapper UI
is out of scope for the identity pack's first iteration, Authelia+LLDAP ships a
working non-CLI admin story on day one at ~35 MB combined — still far under any
tier floor.

## 3. Notify (LAN SMTP first)

**What the EMR consumers expect.** Both EMR candidates are plain SMTP clients —
neither embeds a mail server:

- GNU Health runs on Tryton; Tryton "does not have any email server, it uses an
  external SMTP server to deliver email" ([Tryton discuss, 2021](https://discuss.tryton.org/t/what-is-the-configuration-to-send-email/3857));
  SMTP URI lives in `trytond.conf` `[email]` (e.g. [gnu-health-server-docker trytond.conf](https://github.com/OpenDx28/gnu-health-server-docker/blob/develop/trytond.conf))
  and the notification-email module documents `[notification_email]` settings
  ([Tryton docs](https://docs.tryton.org/8.0/modules-notification-email/configuration.html)).
- OpenMRS sends via Spring/JavaMail configured through `openmrs-runtime.properties`
  (`mail.smtp.*` keys) — see [Overriding OpenMRS Default Runtime Properties](https://openmrs.atlassian.net/wiki/spaces/docs/pages/25469996/Overriding+OpenMRS+Default+Runtime+Properties)
  (verify exact keys when the EMR pack is vetted).

So the appliance only needs to *be* an SMTP endpoint on the LAN. Appointment
reminders arrive as ordinary mail to patient addresses; the notify layer's job is
durable queueing + fan-out to transports (LAN SMTP now; SMS/Meshtastic later).

**Full MTA vs tiny sink of our own.** Recommendation: **OpenSMTPD** (in Debian 12
main, a few MB on disk, negligible RAM, on-disk queue with retry semantics for
free) as the LAN-facing listener on 25/587, with ARCA's notify API submitting via
localhost SMTP and later transports (SMS modem, Meshtastic) implemented as ARCA-side
consumers of its own SQLite dispatch queue. Writing our own SMTP sink (aiosmtpd is
the obvious Python base) is tempting given our pipeline discipline, but a mail
queue's value is precisely the boring parts — durable spool, retry/backoff, bounce
handling, concurrent senders (EMR + ERP + scribe at once) — and reimplementing them
is exactly the "hard to test, fails silently at 3 AM" class of code. Postfix is
likewise fine but heavier to configure than the job needs; OpenSMTPD's config for
"accept LAN, deliver local relay, queue on disk" is ~15 lines. The `send(to,
message, urgency)` API remains ours regardless; SMTP is one ingress, not the
architecture.

## 4. Federation: signed credential bundles by sneakernet (Kanidm)

What exists today vs what we'd build:

- **Exists:** Kanidm's online backup is already a **single JSON file containing the
  full credential store** (hashes, passkey public keys) — export via scheduled
  backup or `kanidmd database backup`, import via `kanidmd database restore`
  ([Big Iron](https://www.bigiron.cc/guides/kanidm-on-debian-an-identity-server-with-passkeys-and-ldap-in-one-binary),
  [release notes 1.9.0](https://github.com/kanidm/kanidm/blob/master/RELEASE_NOTES.md)).
  That is a plausible sneakernet vehicle **if** wrapped: our `arca` tooling signs
  the JSON (existing pipeline signing discipline), encrypts it to the destination
  site's key, and version-pins it (restore must match server version — so bundles
  carry the Kanidm version and the tooling refuses mismatches).
- **Exists for live links:** Kanidm's built-in replication covers the "LAN/WAN when
  links exist" branch without us building anything.
- **Would need building:** (a) selective export — backup/restore is whole-database,
  so "send clinic B only these 12 staff accounts" needs either SCIM-based export
  (Kanidm speaks SCIM; a SCIM-pull tool is small) or a person-by-person API export
  via the OpenAPI client; (b) the signing/encryption envelope + import-side
  verification CLI; (c) conflict semantics (same user edited on two sites) — likely
  "credential bundles are additive, last-writer-wins per attribute, admin
  confirms". For the Authelia+LLDAP alternative the equivalent is a GraphQL/CLI
  export of LLDAP users; equally buildable, less standardized.
- Note: passkeys are origin-bound, so **passkeys do not transfer across sites**;
  sneakernet bundles realistically carry password/TOTP credential material and
  group membership, with passkey re-enrolment via reset-link QR at the destination.
  Worth stating plainly in the identity-pack spec.

## 5. Open questions for the design wave

1. **Site naming & TLS:** Kanidm requires TLS and binds passkeys to
   `domain`/`origin`. What is the per-site naming scheme (fixed `idm.<site>.arca`
   under an appliance CA? mDNS?), and how does the appliance CA get trusted by
   clinic laptops/phones offline?
2. **Admin wrapper scope:** does the identity pack's first iteration include the
   ARCA "people" UI wrapping the Kanidm API (add user, reset link/QR, group
   membership), or do we ship CLI runbook first and UI second? This is the
   Kanidm-vs-Authelia+LLDAP flip condition.
3. **Kanidm packaging:** official container vs community-PPA deb on the Debian 12
   appliance — the container is the upstream-documented route but adds a container
   runtime dependency to the base; the PPA is explicitly community-supported.
   (Same question, softer, for OpenSMTPD: Debian package, no container needed.)
4. **Kolibri prototype:** stand up kolibri-oidc-client-plugin against Kanidm and
   verify learner-account creation, progress-record continuity, and offline
   behaviour before the university pack spec commits.
5. **Footprint validation:** no official Kanidm RAM figure exists; measure RSS
   under OIDC login load on the Pi-class floor before locking tier numbers
   (provisional-floors rule applies).
6. **Bundle semantics:** whole-DB JSON vs SCIM selective export; signing envelope
   format; version-mismatch refusal UX; conflict policy.
7. **Notify ingress auth:** does LAN SMTP accept from any LAN host (trusted-LAN
   posture) or require per-pack credentials? How do SMS/Meshtastic transports
   subscribe to the notify queue — maildir, SQLite outbox, or internal API?
8. **OpenMRS mail keys:** confirm exact `mail.smtp.*` runtime properties and
   whether appointment-reminder modules bypass core mail config.

## 6. Upstream auth surfaces (owner requirement, added 2026-12-07)

Owner direction: the IdP choice must be driven by what the OSS platforms ARCA
integrates can or will actually support — their auth surfaces are the deciding
evidence. All sources accessed 2026-12-07.

| Platform | Local accounts | LDAP | OAuth2/OIDC client (SSO login) | SAML | Header/proxy auth |
|---|---|---|---|---|---|
| **Kolibri** | Yes (only built-in) | No | Yes — official `kolibri-oidc-client-plugin`, early-stage | No | No |
| **OpenMRS** | Yes (core) | No maintained module | Yes — `openmrs-module-oauth2login`, works but flagged for rework | No | No |
| **GNU Health** | Yes (Tryton) | **Yes — official `trytond_ldap_authentication` module; the *only* federation path** | No module | No | No (protocol-level auth) |
| **OpenEMR** | Yes (only option) | No (only a 2007 thread) | **No** — OpenEMR is an OIDC *server* for its API, not a client | No | No |
| **OpenBoxes** (OSS) | Yes (only option) | No (zero LDAP deps in build) | No (zero OAuth deps in build) | No | No |
| **ERPNext** (Frappe) | Yes | **Yes — built into Frappe core (LDAP Settings doctype)** | **Yes — Social Login Keys (OAuth2/OIDC), mature** | Not in core | No |

### Per-platform evidence

**Kolibri**
- Official OIDC client plugin: "This package provides Kolibri users with the
  ability to authenticate against an OpenID provider."
  — [learningequality/kolibri-oidc-client-plugin](https://github.com/learningequality/kolibri-oidc-client-plugin)
  (repo active as of 2026-07). Real-world config friction reported:
  [Learning Equality community, 2026-07](https://community.learningequality.org/t/complete-oidc-openid-connect-sso-configuration-setup-for-kolibri/4011).
- Kolibri also ships an OIDC *provider* plugin (Kolibri as IdP for others):
  [kolibri-oidc-provider-plugin](https://github.com/learningequality/kolibri/tree/develop/python_packages/kolibri-oidc-provider-plugin).
- No LDAP, SAML, or trusted-header auth anywhere in core or plugin index.

**OpenMRS**
- "`openmrs-module-oauth2login` … delegates user authentication to an OAuth 2.0
  resource provider. It turns OpenMRS into an OAuth 2.0 *client* as soon as the
  module is installed and running," with on-the-fly user creation and claim
  mapping (`openmrs.mapping.user.username=preferred_username`, etc.); a Keycloak
  walkthrough ships in the repo.
  — [module README](https://github.com/openmrs/openmrs-module-oauth2login/blob/master/README.md),
  [readme/Keycloak.md](https://github.com/openmrs/openmrs-module-oauth2login/blob/master/readme/Keycloak.md)
- Maturity caveat from core dev (ibacher, 2025-10-10): "the oauth2login module
  needs to be re-worked to support the authentication module."
  — [OpenMRS Talk](https://talk.openmrs.org/t/how-to-connect-openmrs-module-oauth2login-to-openmrs-via-keycloak-and-enable-auto-user-creation/47183/9)
- The older `openmrs-module-oauth2` is an OAuth2 *provider* for API clients, not
  SSO login: [OpenMRS wiki](https://openmrs.atlassian.net/wiki/display/projects/OpenMRS+OAuth2+module+-+for+Client+Developers).
- No maintained LDAP module found; core auth is local accounts.

**GNU Health**
- Tryton ships an official, current LDAP module: "The LDAP authentication module
  allows to authenticate users via a LDAP server … the `ldap` method must be
  added to the `authentications` methods list" — documented for 7.0 and 7.6.
  — [docs.tryton.org](https://docs.tryton.org/7.0/modules-ldap-authentication/index.html),
  [configuration reference](https://docs.tryton.org/7.6/modules-ldap-authentication/configuration.html).
  URI follows RFC 2255 "extended to support SSL and STARTTLS" — so Kanidm's
  LDAPS-only gateway is compatible.
- GNU Health's own admin docs have a "Central Authentication" page built on that
  module ("Install the following Tryton module trytond_ldap-authentication").
  — [GNU Health tech guide](https://docs.gnuhealth.org/his/techguide/administration/centralauthentication.html)
- Tryton authenticates at the protocol level (session tokens over
  JSON-RPC/XML-RPC); there is no OIDC module and no reverse-proxy header-auth
  concept. **LDAP is GNU Health's only federation surface.**

**OpenEMR**
- OpenEMR is itself an OAuth2/OIDC **authorization server** (league/oauth2-server;
  `src/Common/Auth/OpenIDConnect/*`; SMART on FHIR v2.2.0) for API access:
  [AUTHENTICATION.md](https://github.com/openemr/openemr/blob/master/Documentation/api/AUTHENTICATION.md),
  [SMART_ON_FHIR.md](https://github.com/openemr/openemr/blob/master/Documentation/api/SMART_ON_FHIR.md),
  [DeepWiki API overview](https://deepwiki.com/openemr/openemr/6.1-rest-api).
- UI login is local accounts only; no external-IdP login, no maintained LDAP
  (only a [2007 community thread](https://community.open-emr.org/t/authentication-info-ldap/5148)),
  no trusted-header auth. Community members hand-roll Keycloak SSO themselves:
  [SSO implementation into OpenEMR, 2023](https://community.open-emr.org/t/sso-implementation-into-openemr/21058).
- Security posture note: [VulnCheck advisory, 2026-08-03](https://www.vulncheck.com/advisories/openemr-oauth2-dynamic-client-registration-unauthorized-fhir-access) —
  improper authentication in OAuth2 dynamic client registration, OpenEMR ≤ 8.2.0.
- Consequence for ARCA: **no IdP choice changes OpenEMR's login.** It stays on
  local accounts; the identity pack can only align usernames/provisioning.

**OpenBoxes (OSS)**
- The OSS Grails codebase has **no LDAP, OAuth, SAML, or proxy-auth
  dependencies at all** — verified in
  [build.gradle @ develop](https://raw.githubusercontent.com/openboxes/openboxes/develop/build.gradle)
  (fetched 2026-12-07): auth-related deps are session/form login plus
  commons-email for notifications. API access is session-cookie or HTTP Basic:
  [OpenBoxes API auth docs](https://docs.openboxes.com/en/develop/api-guide/authentication/).
- The "Company Sign-In (SSO)" page at [openboxes.cloud](https://openboxes.cloud/docs/integrations/sso-providers)
  belongs to **OpenBoxes Lift, the hosted commercial product** — not the OSS
  codebase ARCA would package.
- Consequence: like OpenEMR, OpenBoxes stays local-accounts regardless of IdP.

**ERPNext (Frappe)**
- LDAP is in Frappe core: the `LDAP Settings` doctype
  (`frappe/integrations/doctype/ldap_settings/`, ldap3-based, StartTLS support
  since 2018: [commit c55127f7](https://gitlab.billjc.com/shenhao589/frappe/-/blob/651df31590001387ad17bb5f2e30fdbc5a4f4344/frappe/integrations/doctype/ldap_settings/ldap_settings.py)),
  official manual: [ERPNext LDAP Integration](https://github.com/frappe/erpnext_documentation/blob/master/erpnext_documentation/www/docs/v13/user/manual/en/erpnext_integration/ldap-integration.md).
  Bind+search based → compatible with a read-only LDAP directory.
- OIDC/OAuth2 login via Social Login Keys is a documented, working path:
  [Frappe OpenID Connect guide](https://docs.frappe.io/framework/user/en/guides/integration/openid_connect_and_frappe_social_login);
  authentik maintains an official ERPNext integration page
  ([integrations.goauthentik.io](https://integrations.goauthentik.io/development/frappe/));
  Keycloak works with known config friction
  ([Frappe forum, 2023](https://discuss.frappe.io/t/openid-connect-with-keycloak-blank-page-after-login/102423)).
- No SAML in core; no trusted-header auth.

### Matrix vs recommendation

**The matrix confirms the Kanidm recommendation — and sharpens *why*.**

Read row by row:

- **OIDC client support** exists (natively or via official plugin/module) in
  Kolibri, OpenMRS, and ERPNext — three of the six. Kanidm's first-class OIDC
  serves all three; Authelia's certified OIDC serves them equally well. No
  separation here.
- **LDAP is not a fallback — it is GNU Health's *only* federation surface**, and
  one of ERPNext's two. Both consumers are bind+search only (Tryton's
  `ldap_authentication` and Frappe's LDAP Settings both authenticate by binding
  as the user; neither writes to the directory), so **Kanidm's read-only LDAPS
  gateway is sufficient, not a compromise**. Tryton's RFC-2255 URI extension
  explicitly supports SSL, matching Kanidm's LDAPS-only, no-StartTLS stance.
  Kanidm covers both required protocols in one process; the Authelia+LLDAP stack
  needs both halves to cover the same ground.
- **OpenEMR and OpenBoxes are local-only no matter what.** No candidate IdP
  changes that; they become a provisioning/username-alignment problem (and a
  documented limitation), not a selection criterion. This also defuses the
  "Authelia+LLDAP has read/write LDAP" advantage — there is no upstream that
  *needs* to write to the directory.
- **No upstream supports trusted-header/proxy auth**, so Authelia's
  forward-auth/reverse-proxy companion model buys nothing for these six
  platforms. That was Authelia's structural advantage in the abstract; the
  matrix erases it.
- One Kanidm-specific operational note the matrix surfaces: LDAP binds require
  Kanidm's separate per-person Unix/LDAP password (passkey-only users can't bind
  over LDAP). The identity-pack spec must decide whether GNU Health/ERPNext
  users get that second credential by default.

**Verdict: recommendation unchanged — Kanidm primary, Authelia+LLDAP runner-up —
but the justification shifts** from "Kanidm's single-artifact resilience" to
"the upstream matrix needs exactly OIDC + read-only-LDAPS, which is precisely
Kanidm's shape, and the runner-up's extra capabilities (read/write LDAP,
forward-auth) serve no upstream we integrate."

Additional open questions raised by the matrix:

9. **OpenEMR/OpenBoxes account alignment:** with no federation surface, do we
   provision matching usernames from the IdP into these packs (SCIM-ish
   one-way sync), or accept fully separate account silos with a documented
   runbook?
10. **OpenMRS module rework:** track upstream's planned rework of
    `openmrs-module-oauth2login` before the EMR pack commits; test against
    Kanidm specifically (all public walkthroughs use Keycloak).
11. **Kolibri plugin prototype** (carried from §5) is now confirmed as the
    *only* Kolibri federation path — raise its priority accordingly.
