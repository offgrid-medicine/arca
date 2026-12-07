"""Build-time offline guard: pages WE generate must never link the live
internet.

The appliance serves ZIMs to devices with no connectivity, so an absolute
``http(s)://`` (or protocol-relative ``//host``) ``href``/``src`` in a
generated page is a dead link at best and a privacy leak at worst. The ZIM
builders (:mod:`compendium.zim`) run every page they generate through
:func:`assert_no_external_links` before writing it, making this bug class
un-shippable (content-quality Task 5).

Only real link attributes count: ``mailto:``, ``#fragment``, root- and
path-relative URLs are legitimate offline links and are never flagged.
Scraped third-party ZIMs are out of scope here — those are report-only via
``image/smoke-test.sh``.
"""

import re

# href/src attribute values, single-quoted, double-quoted or unquoted. The
# lookbehind keeps data-href= & friends from matching as plain href=.
_ATTR_RE = re.compile(
    r"""(?<![\w-])(?:href|src)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""",
    re.IGNORECASE,
)


class ExternalLinkError(Exception):
    """A generated page carries external link(s) and must not ship."""

    def __init__(self, context: str, links: list[str]):
        self.context = context
        self.links = list(links)
        joined = ", ".join(self.links)
        super().__init__(
            f"{context}: external link(s) break the offline rule: {joined}"
        )


def external_links(html: str) -> list[str]:
    """Absolute ``http(s)://`` and protocol-relative ``//host`` href/src
    values in ``html``, in document order."""
    links = []
    for match in _ATTR_RE.finditer(html):
        value = next(group for group in match.groups() if group is not None)
        value = value.strip()
        if value.lower().startswith(("http://", "https://", "//")):
            links.append(value)
    return links


def assert_no_external_links(html: str, context: str) -> None:
    """Raise :class:`ExternalLinkError` naming ``context`` and every
    external link found in ``html``."""
    links = external_links(html)
    if links:
        raise ExternalLinkError(context, links)
