from __future__ import annotations

import logging
from unittest.mock import MagicMock

import httpx
import pytest
import respx

from watcher_cog import handler, heartbeat, jobs, sites
from watcher_cog.sites import Site

UP = Site("site-up", "https://up.example/health")
DOWN = Site("site-down", "https://down.example/health")


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEALTHCHECKS_PING_KEY", "the-key")


@respx.mock
def test_a_site_that_answers_is_pinged_by_its_slug() -> None:
    respx.get(UP.url).respond(200)
    ping = respx.get("https://hc-ping.com/the-key/site-up").respond(200)

    assert sites.check_sites([UP]) == {"up": ["site-up"], "down": []}
    assert ping.call_count == 1


@respx.mock
@pytest.mark.parametrize("status", [403, 404, 500, 502, 503])
def test_an_error_status_is_down_and_not_pinged(status: int) -> None:
    respx.get(DOWN.url).respond(status)

    # respx fails the test on any request it was not told to expect.
    assert sites.check_sites([DOWN]) == {"up": [], "down": ["site-down"]}


@respx.mock
@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout])
def test_a_site_that_cannot_be_reached_is_down_and_not_pinged(
    error: type[httpx.HTTPError],
) -> None:
    respx.get(DOWN.url).mock(side_effect=error("no answer"))

    assert sites.check_sites([DOWN]) == {"up": [], "down": ["site-down"]}


@respx.mock
def test_one_site_down_does_not_stop_anothers_ping() -> None:
    respx.get(DOWN.url).mock(side_effect=httpx.ConnectTimeout("no answer"))
    respx.get(UP.url).respond(200)
    ping = respx.get("https://hc-ping.com/the-key/site-up").respond(200)

    assert sites.check_sites([DOWN, UP]) == {
        "up": ["site-up"],
        "down": ["site-down"],
    }
    assert ping.call_count == 1


@respx.mock
def test_a_redirect_is_followed_to_its_answer() -> None:
    respx.get(UP.url).respond(301, headers={"Location": "https://new.example/"})
    respx.get("https://new.example/").respond(200)
    respx.get("https://hc-ping.com/the-key/site-up").respond(200)

    assert sites.check_sites([UP])["up"] == ["site-up"]


@respx.mock
def test_a_failed_ping_does_not_fail_the_check_or_log_the_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    respx.get(UP.url).respond(200)
    respx.get("https://hc-ping.com/the-key/site-up").respond(500)

    with caplog.at_level(logging.INFO, logger=heartbeat.log.name):
        assert sites.check_sites([UP])["up"] == ["site-up"]

    failed = [r for r in caplog.records if "ping failed" in r.getMessage()]
    assert failed
    assert not any("the-key" in caplog.handler.format(r) for r in failed)


@respx.mock
def test_a_site_being_down_is_a_warning_not_an_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An error line would be a Sentry event every minute of an outage."""
    respx.get(DOWN.url).respond(503)
    with caplog.at_level(logging.INFO):
        sites.check_sites([DOWN])

    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


@respx.mock
def test_without_a_ping_key_production_fails_before_asking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HEALTHCHECKS_PING_KEY")
    with pytest.raises(RuntimeError, match="HEALTHCHECKS_PING_KEY"):
        sites.check_sites([UP])


@respx.mock
def test_outside_production_nothing_is_pinged_and_no_key_is_needed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("HEALTHCHECKS_PING_KEY")
    respx.get(UP.url).respond(200)

    assert sites.check_sites([UP])["up"] == ["site-up"]


def test_every_site_has_a_slug_of_its_own() -> None:
    slugs = [s.slug for s in sites.SITES]
    assert len(set(slugs)) == len(slugs)


def test_an_event_naming_the_site_check_runs_it_and_checks_no_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(handler, "load_secrets", MagicMock())
    answer = {"up": ["site-up"], "down": []}
    monkeypatch.setattr(jobs.sites, "check_sites", MagicMock(return_value=answer))
    check = MagicMock()
    ping = MagicMock()
    monkeypatch.setattr(handler.watcher, "check", check)
    monkeypatch.setattr(handler.heartbeat, "ping", ping)

    result = handler.lambda_handler({"job": "site-check"}, None)

    assert result == {"job": "site-check", **answer}
    check.assert_not_called()
    ping.assert_not_called()
