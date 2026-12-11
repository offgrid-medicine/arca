"""ARCA OIDC shim — wraps the official kolibri-oidc-client-plugin package.

Kanidm's userinfo emits `preferred_username`, which the official plugin's
backend does not read (it looks for `nickname`/`username` only, and fails
with "the given username must be set"). This shim enables the official
package's flow (routes, options, settings) while substituting a backend
subclass that falls back to `preferred_username` — the subclass hook the
underlying mozilla-django-oidc library intends for exactly this.
"""
from django.conf import settings
from django.urls import reverse

from kolibri.core.hooks import LogoutRedirectHook
from kolibri.plugins import KolibriPluginBase
from kolibri.plugins.hooks import register_hook


class ARCAOIDCShim(KolibriPluginBase):
    # Reuse the official package's URLconf, options spec, and Django
    # settings; arca_oidc_shim.settings overrides only the backend.
    root_view_urls = "root_urls"
    django_settings = "settings"
    kolibri_options = "options"


# NOTE (Task 7 live verify): the original shim also declared a
# WebpackBundleHook for a Kolibri login-button bundle. The official PyPI
# wheel ships no built frontend for that id, and Kolibri's auth page
# render reads the (nonexistent) bundle's build stats file and 500s the
# whole login page (WebpackError, FileNotFoundError on
# *_stats.json) — local username/password login broke with it. The SSO
# entry stays the documented operator link (/oidcauthenticate/); no
# button renders either way, so the hook served nothing and is gone.

@register_hook
class EnableOIDCClient(LogoutRedirectHook):
    @property
    def url(self):
        logout_endpoint = settings.OIDC_OP_LOGOUT_ENDPOINT
        if logout_endpoint:
            return "{endpoint}/?post_logout_redirect_uri={server}{redirect}".format(
                endpoint=logout_endpoint,
                server=settings.OIDC_CLIENT_URL,
                redirect=reverse(settings.OIDC_AUTHENTICATION_CALLBACK_URL),
            )
        return "/"
