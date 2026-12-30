"""Scheduled jobs: asks the API makes on a schedule, with no folder to watch.

A watcher asks for work because files are in its folder. A job asks
because it is time: its own EventBridge schedule (declared in
mini-app-polis/infra) invokes this function with ``{"job": "<name>"}`` and
the job is asked for once, unconditionally, as an operator's run would be.

A ``run`` job asks for a cog's run, which the API puts on that cog's queue;
what the run does, and whether it writes anything, is the receiving cog's to
decide. A ``check`` job asks the API to do a piece of work itself, and the
API answers what it did.

The site check (:mod:`watcher_cog.sites`) is scheduled the same way but asks
the API for nothing: it looks at the public sites itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from mini_app_polis import logger as logger_mod

from watcher_cog import api_trigger, sites

log = logger_mod.get_logger()


@dataclass(frozen=True)
class Job:
    """One scheduled ask: the API route and the body it is sent."""

    name: str
    api_path: str
    parameters: dict[str, object] = field(default_factory=dict)
    #: ``run`` enqueues a cog's run; ``check`` is done by the API itself.
    kind: Literal["run", "check"] = "run"


#: Every job a schedule may name.
JOBS: dict[str, Job] = {
    # deejay-cog's library job (scan, trash, identify, backfill, sync,
    # duplicates). Whether each step reads or writes is deejay-cog's own
    # (a feature flag per step, off unless set).
    "library-backfill": Job(
        name="library-backfill",
        api_path="/v1/deejay/runs",
        parameters={"mode": "library-backfill"},
    ),
    # deejay-cog's library reconcile, on its own schedule rather than as a
    # step of the backfill's run, so it has a whole run's time to write in.
    # Whether it reads or writes is deejay-cog's own (a feature flag, off
    # unless set).
    "library-reconcile": Job(
        name="library-reconcile",
        api_path="/v1/deejay/runs",
        parameters={"mode": "library-reconcile"},
    ),
    # deejay-cog's new-music intake, asked for whatever is in the input
    # folder. The music-uploads watcher claims each file once per version,
    # so a file it already asked for (one left past a run's cap, or moved
    # back into the folder) is never asked for again; this ask names no
    # file, so no claim stands in its way. Whether the run reads or writes
    # is deejay-cog's own (a feature flag), and a run that finds the folder
    # empty sends nothing.
    "new-music-sweep": Job(
        name="new-music-sweep",
        api_path="/v1/deejay/runs",
        parameters={"mode": "new-music"},
    ),
    # deejay-cog's set sweep, asked for on a schedule as well as by the
    # dj-sets watcher. The sweep's repair pass (the TIDAL backfill and
    # missing playlists), the daily re-match, SwingStation publishing and
    # the playlist snapshots run every sweep, new files or not, so they need
    # a run even when no set has been uploaded. A sweep over an empty folder
    # is an idle run.
    "process-new-files": Job(
        name="process-new-files",
        api_path="/v1/deejay/runs",
        parameters={"mode": "process-new-files"},
    ),
    # The API's quiet sweep of its own faults: a 502, 503 or 504 Issue whose
    # route has gone SIGNAL_FAULT_QUIET_HOURS (the API's setting) without
    # the fault is commented and closed. A 500's Issue is never closed here.
    "api-fault-quiet-sweep": Job(
        name="api-fault-quiet-sweep",
        api_path="/v1/signals/api-faults/quiet-sweep",
        kind="check",
    ),
}


def run_job(name: str) -> dict[str, object]:
    """Ask for one job and return what it came to, for the invocation log.

    A run job returns its queue message id (``message_id``); a check job
    returns the API's answer (``result``). The site check returns which sites
    are up and which are down, and a site that is down does not raise. An
    unknown name raises
    ``ValueError``, so a schedule that drifts from this table fails loudly
    instead of asking for nothing. A failed ask raises, so the invocation is
    an error the function's alarm counts.
    """
    if name == sites.JOB_NAME:
        return sites.check_sites()
    job = JOBS.get(name)
    if job is None:
        known = ", ".join(sorted([*JOBS, sites.JOB_NAME]))
        raise ValueError(f"no job named {name!r} (known: {known})")
    if job.kind == "check":
        result = api_trigger.check(job.api_path, parameters=dict(job.parameters))
        log.info("[%s] checked: %s", name, result or "-")
        return {"result": result}
    fired = api_trigger.fire(job.api_path, parameters=dict(job.parameters))
    log.info(
        "[%s] asked: message %s%s",
        name,
        fired.message_id or "-",
        " (deduplicated)" if fired.deduplicated else "",
    )
    return {"message_id": fired.message_id}
