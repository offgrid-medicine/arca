"""ARCA OIDC shim — wraps the official kolibri-oidc-client-plugin package.

Kanidm's userinfo emits `preferred_username`, which the official plugin's
backend does not read (it looks for `nickname`/`username` only, and fails
with "The given username must be set"). This shim enables the official
package's flow (routes, options, settings) while substituting a backend
subclass that falls back to `preferred_username` — the subclass hook the
underlying mozilla-django-oidc library intends for exactly this.
"""
from django.conf import settings
from django.urls import reverse

from kolibri.core.hooks import LogoutRedirectHook
from kolibri.core.webpack import hooks as webpack_hooks
from kolibri.plugins import KolibriPluginBase
from kolibri.plugins.hooks import register_hook
from kolibri.plugins.user_auth import hooks as user_auth_hooks


class ARCAOIDCShim(KolibriPluginBase):
    # Reuse the official package's URLconf, options spec, and Django
    # settings; arca_oidc_shim.settings overrides only the backend.
    root_view_urls = "root_urls"
    django_settings = "settings"
    kolibri_options = "options"


@register_hook
class LoginItem(webpack_hooks.WebpackBundleHook):
    # The official PyPI wheel ships no built frontend bundle for this id,
    # so no button renders; the SSO entry URL is documented instead.
    bundle_id = "openid_login_item"


@register_hook
class LoginItemInclusionHook(user_auth_hooks.UserAuthSyncHook):
    bundle_class = LoginItem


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
