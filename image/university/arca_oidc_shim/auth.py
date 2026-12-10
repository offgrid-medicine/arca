"""Claim-compatible backend for Kanidm.

Kanidm's userinfo sends `preferred_username` (OIDC standard claim); the
official backend reads `nickname`/`username` only and user creation dies
with "The given username must be set". mozilla-django-oidc exposes
get_username precisely so providers like Kanidm can be supported without
forking: try the official claims first, fall back to `preferred_username`.
"""
from kolibri_oidc_client_plugin.auth import OIDCKolibriAuthenticationBackend


class ARCAOIDCAuthenticationBackend(OIDCKolibriAuthenticationBackend):
    def get_username(self, claim):
        return (
            claim.get("nickname")
            or claim.get("username")
            or claim.get("preferred_username")
        )
