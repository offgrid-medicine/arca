"""The thin Kanidm DirectoryClient (identity-notify plan, Task 4).

Implements the PeopleDirectory protocol over Kanidm's v1 HTTPS API with
the root-only service-account bearer token (the file the identity
installer writes 0600: /etc/arca/kanidm-service-account). Everything
testable lives in Task 2's pure core (compendium.identity); this client is
deliberately thin: one httpx call per operation, no caching, no retries —
the appliance LAN is loopback-grade reliable and a wedged directory should
surface as a 5xx page, not a stale success.

Interface shape, per the plan:

- list_persons / apply_person — the identity.DirectoryClient protocol the
  bundle importer consumes (PersonState, additive group merge).
- The people-admin page's needs: list_groups, create_person, update_attrs,
  set_membership, person_in_group, reset_credential_link.

T7 LIVE VERIFY markers pin the paths a probe cannot settle without a live
Kanidm: which attribute carries the record timestamp (LWW needs a stable
per-record clock; the importer clamps far-future bundles, so a wrong
`updated_at` source skews conflict resolution), the exact membership
add/remove v1 calls, and the update-intent response shape.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

import httpx

from compendium.identity import DirectoryClient, PersonState


@runtime_checkable
class PeopleDirectory(DirectoryClient, Protocol):
    """DirectoryClient plus the people-admin operations the service needs.
    Tests double this with an in-memory fake (tests/test_people.py); the
    Kanidm client below implements it against the v1 HTTPS API."""

    def list_groups(self) -> list[str]: ...

    def create_person(self, name: str, displayname: str, email: str) -> None: ...

    def update_attrs(self, name: str, attrs: dict[str, str]) -> None: ...

    def set_membership(self, group: str, person: str, member: bool) -> None: ...

    def person_in_group(self, person: str, group: str) -> bool: ...

    def person_is_active(self, person: str) -> bool: ...

    def reset_credential_link(self, person: str, ttl_seconds: int = 3600) -> str: ...


class KanidmError(Exception):
    """The directory refused or did not answer; safe to log and map to a
    plain-language 5xx for the operator."""


def _first(attrs: dict, key: str) -> str | None:
    values = attrs.get(key)
    if isinstance(values, list) and values:
        return str(values[0])
    if isinstance(values, str):
        return values
    return None


@dataclass
class KanidmDirectory:
    """PeopleDirectory over Kanidm's v1 API.

    `transport` is a test-only seam (httpx.MockTransport); production uses
    TLS against the site CA (`ca_cert`, /etc/arca/kanidm/ca.pem) since
    Kanidm serves https://SITE_DOMAIN:8443 with the per-site certificate.
    """

    base_url: str
    token: str
    ca_cert: Path | str | None = None
    transport: httpx.BaseTransport | None = None
    timeout: float = 10.0

    def _client(self) -> httpx.Client:
        verify: bool | str = str(self.ca_cert) if self.ca_cert else True
        return httpx.Client(
            base_url=self.base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {self.token}"},
            verify=verify,
            transport=self.transport,
            timeout=self.timeout,
        )

    def _request(self, method: str, path: str, payload: dict | None = None):
        with self._client() as client:
            try:
                response = client.request(method, path, json=payload)
            except httpx.HTTPError as exc:
                raise KanidmError(
                    f"kanidm did not answer ({method} {path}): {exc}"
                ) from exc
        if response.status_code >= 400:
            raise KanidmError(
                f"kanidm refused {method} {path} with "
                f"{response.status_code}: {response.text[:200]}"
            )
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise KanidmError(
                f"kanidm returned a malformed response for {method} {path}"
            ) from exc

    # --- directory reads -------------------------------------------------

    def list_persons(self) -> dict[str, PersonState]:
        persons_payload = self._request("GET", "/v1/person") or []
        groups_payload = self._request("GET", "/v1/group") or []
        members: dict[str, set[str]] = {}
        for entry in groups_payload:
            attrs = entry.get("attrs", {})
            group = _first(attrs, "name")
            if group is None:
                continue
            members[group] = {
                str(value) for value in attrs.get("member", []) if value
            }
        persons = {}
        for entry in persons_payload:
            attrs = entry.get("attrs", {})
            name = _first(attrs, "name")
            if name is None:
                continue
            person_groups = sorted(
                group for group, names in members.items() if name in names
            )
            persons[name] = PersonState(
                attrs={
                    key: _first(attrs, key)
                    for key in ("displayname", "mail")
                    if _first(attrs, key) is not None
                },
                groups=person_groups,
                # T7 LIVE VERIFY: pin the attribute Kanidm exposes as the
                # record clock (LWW conflict resolution depends on a stable
                # per-record timestamp). Candidates: last_modified.
                updated_at=_first(attrs, "last_modified") or "",
            )
        return persons

    def list_groups(self) -> list[str]:
        payload = self._request("GET", "/v1/group") or []
        names = [
            _first(entry.get("attrs", {}), "name")
            for entry in payload
            if isinstance(entry, dict)
        ]
        return sorted(name for name in names if name)

    def person_in_group(self, person: str, group: str) -> bool:
        payload = self._request("GET", f"/v1/group/{group}")
        if not isinstance(payload, dict):
            return False
        attrs = payload.get("attrs", payload)
        # T7 LIVE VERIFY (kanidm 1.12.2): the v1 group record lists
        # members as SPNs — "arca_admin@pilot.arca.internal", never the
        # bare name — while the session user is the bare name (the
        # preferred_username claim with prefer-short-username). Match the
        # bare name or its SPN prefix; an exact bare-name compare never
        # fires and every admin is locked out.
        members = {str(value) for value in attrs.get("member", [])}
        return any(
            member == person or member.startswith(person + "@")
            for member in members
        )

    def person_is_active(self, person: str) -> bool:
        """Account validity gate for require_admin. FAILS CLOSED: any
        directory error, missing record, or unparseable validity window
        denies (an uncertain account is never allowed).

        T7 LIVE VERIFY: pin the attribute Kanidm exposes for account
        expiry on the pinned 1.12.2 build (candidate: `account_expire`,
        an RFC3339 timestamp; absent/null = never expires).
        """
        try:
            payload = self._request("GET", f"/v1/person/{person}")
        except KanidmError:
            return False
        if not isinstance(payload, dict):
            return False
        attrs = payload.get("attrs", payload)
        expire = attrs.get("account_expire")
        if not expire:
            return True
        stamp = expire[0] if isinstance(expire, list) else expire
        try:
            # fromisoformat parses a trailing "Z" natively (3.11+).
            parsed = datetime.fromisoformat(str(stamp))
        except ValueError:
            return False
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed > datetime.now(UTC)

    # --- directory writes -------------------------------------------------

    def create_person(self, name: str, displayname: str, email: str) -> None:
        self._request(
            "POST",
            "/v1/person",
            {"attrs": {"name": [name], "displayname": [displayname],
                       "mail": [email]}},
        )

    def update_attrs(self, name: str, attrs: dict[str, str]) -> None:
        self._request(
            "PATCH",
            f"/v1/person/{name}",
            {"attrs": {key: [value] for key, value in attrs.items()}},
        )

    def set_membership(self, group: str, person: str, member: bool) -> None:
        # T7 LIVE VERIFY (kanidm 1.12.2): both calls hit
        # /v1/group/{group}/_attr/member with a RAW JSON ARRAY body
        # (["person"] — an object body 422s, and the person-in-path
        # DELETE is a 404 route). Adding is POST, removing is DELETE on
        # the SAME path.
        if member:
            self._request(
                "POST", f"/v1/group/{group}/_attr/member", [person]
            )
        else:
            self._request("DELETE", f"/v1/group/{group}/_attr/member", [person])

    def reset_credential_link(self, person: str, ttl_seconds: int = 3600) -> str:
        # T7 LIVE VERIFY (kanidm 1.12.2): minting a reset intent is a
        # GET with the TTL as a QUERY parameter — POST to the same path
        # is answered 405. The 200 body is {"token": ..., "expiry_time":
        # <epoch>}; the token mints the /ui/reset link the person opens
        # to enrol their own credentials (credentials NEVER travel
        # through arca-people). Live token shape is a short hyphenated
        # string (~28 chars) — far inside the QR capacity.
        payload = self._request(
            "GET",
            f"/v1/person/{person}/_credential/_update_intent"
            f"?ttl={ttl_seconds}",
        )
        token = payload.get("token") if isinstance(payload, dict) else None
        if not token:
            raise KanidmError(
                f"kanidm did not return a reset token for '{person}'"
            )
        return f"{self.base_url.rstrip('/')}/ui/reset?token={token}"

    # --- the bundle-importer boundary (identity.DirectoryClient) ----------

    def apply_person(
        self, name: str, attrs: dict, groups: list[str], create: bool
    ) -> None:
        """Apply one bundle diff. Bundle policy (Task 2): attributes merge
        per-key, group membership merges ADDITIVELY — this client never
        removes a membership the bundle did not place."""
        displayname = str(attrs.get("displayname") or name)
        email = str(attrs.get("mail") or "")
        existing: set[str] = set()
        if create:
            self.create_person(name, displayname, email)
        else:
            updates = {
                key: str(value)
                for key, value in attrs.items()
                if key in ("displayname", "mail") and value
            }
            if updates:
                self.update_attrs(name, updates)
            payload = self._request("GET", f"/v1/person/{name}") or {}
            if isinstance(payload, dict):
                attrs = payload.get("attrs", payload)
                existing = {
                    str(value) for value in attrs.get("memberof", []) if value
                }
        for group in groups:
            if group not in existing:
                self.set_membership(group, name, True)
