"""Reuse the official plugin's OIDC routes unchanged — `import *` carries
both urlpatterns and the `app_name` namespace (`oidc_client`), which a
named-attribute re-export would silently drop."""
from kolibri_oidc_client_plugin.root_urls import *  # noqa: F401,F403
