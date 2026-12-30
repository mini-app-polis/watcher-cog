"""The site check: is each public site answering?

Every minute, on a schedule of its own, this requests each site from outside
the network it is served from and pings that site's Healthchecks.io check
when it answered. A site that does not answer is not pinged, and
Healthchecks alerts once the check has been silent for its period and grace.
So a site that is down, and a check that has stopped running, raise the same
alarm: neither can look healthy by saying nothing.

A site being down is what this looks for, not a failure of the function, so
it is logged and never raised. The function's error alarm stays about the
function.
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx
from mini_app_polis import logger as logger_mod

from watcher_cog import heartbeat

log = logger_mod.get_logger()

#: The job a schedule names to run this.
JOB_NAME = "site-check"

#: Seconds a site has to answer. Sites are requested side by side, so this
#: and a ping's timeout fit the function's own with room to spare.
SITE_TIMEOUT_SECONDS = 10

USER_AGENT = "mini-app-polis-watcher/1 (+https://github.com/mini-app-polis/watcher-cog)"


@dataclass(frozen=True)
class Site:
    """One public address, and the slug of the check that watches it."""

    slug: str
    url: str


SITES: tuple[Site, ...] = (
    Site("site-api-kaianolevine-com", "https://api.kaianolevine.com/health"),
    Site("site-api-deejaytools", "https://api.deejaytools.com/health"),
    Site("site-deejaytools-com", "https://deejaytools.com/"),
)


def is_answering(site: Site) -> bool:
    """Whether ``site`` answers with a success status. Never raises."""
    # no-retry: the next minute is the retry, and the alert waits for several.
    try:
        response = httpx.get(
            site.url,
            timeout=SITE_TIMEOUT_SECONDS,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )
    except httpx.HTTPError as exc:
        log.warning("[%s] not answering: %s", site.slug, type(exc).__name__)
        return False
    if not response.is_success:
        log.warning("[%s] not answering: status %s", site.slug, response.status_code)
        return False
    return True


def _check(site: Site) -> bool:
    answering = is_answering(site)
    if answering:
        heartbeat.ping_slug(site.slug)
    return answering


def check_sites(sites: Sequence[Site] = SITES) -> dict[str, object]:
    """Check every site at once, and say which are up and which are down.

    Side by side, so a site that hangs cannot delay another's ping.
    """
    # Checked first: with no key every site would go unwatched in silence.
    heartbeat.require_ping_key()
    with ThreadPoolExecutor(max_workers=len(sites)) as pool:
        answers = list(pool.map(_check, sites))
    return {
        "up": [s.slug for s, ok in zip(sites, answers, strict=True) if ok],
        "down": [s.slug for s, ok in zip(sites, answers, strict=True) if not ok],
    }
