"""Django settings for the ARCA OIDC shim.

Import everything the official plugin's settings module defines (OIDC
endpoints from options.ini, mozilla_django_oidc in INSTALLED_APPS, ...),
then point AUTHENTICATION_BACKENDS at the claim-compatible subclass.
Kolibri appends plugin AUTHENTICATION_BACKENDS to the base list, so the
final order is: FacilityUserBackend (local logins keep working), then the
shim backend.
"""
from kolibri_oidc_client_plugin.settings import *  # noqa: F401,F403

AUTHENTICATION_BACKENDS = ["arca_oidc_shim.auth.ARCAOIDCAuthenticationBackend"]
