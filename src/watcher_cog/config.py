"""Watcher configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class WatcherConfig:
    """Static mapping from one Drive folder to the thing that processes it.

    The target is an API route. The API claims each file it is told about
    and enqueues onto the owning cog's queue; nothing here talks to a queue,
    and nothing here remembers anything between ticks.
    """

    name: str
    folder_id: str
    #: API route that enqueues this watcher's work, e.g. ``/v1/deejay/runs``.
    #: ``parameters`` is the request body.
    api_path: str
    #: Ask once per file, adding ``drive_file_id`` to the body, rather than
    #: once for the folder. For a cog whose job is one file because a sweep
    #: of the folder would not fit in one Lambda invocation —
    #: transcription-cog.
    per_file: bool = False
    #: Whether downstream empties this folder. True for an inbox whose files
    #: are archived away once processed: a file being there *is* the work,
    #: and the API claims it by id. False for a folder that simply holds
    #: files and always will — live-history's sheets, modified in place and
    #: never removed — where only a new version is work, so each file is
    #: claimed by id *and* modifiedTime.
    drained_by_downstream: bool = True
    parameters: dict[str, object] = field(default_factory=dict)
    """The request body posted to ``api_path``.

    Pins the mode of a cog that runs several: ``dj-sets`` sends
    ``{"mode": "process-new-files"}`` to deejay-cog, ``wcs-notes`` sends
    ``{"mode": "wcs-transcripts"}`` and ``voice-notes`` sends
    ``{"mode": "voicenotes"}`` to transcription-cog. Neither cog has a
    default mode. A ``per_file`` watcher adds ``drive_file_id``; a sweep
    watcher adds ``drive_files``.
    """

    def __post_init__(self) -> None:
        if not self.api_path:
            raise ValueError(f"watcher {self.name!r} needs an api_path")
        if self.per_file and not self.drained_by_downstream:
            # A per-file request carries no revision, so a folder whose
            # files never leave would be one job per file, ever.
            raise ValueError(f"watcher {self.name!r}: per_file needs a drained folder")

    @property
    def target(self) -> str:
        """What this watcher triggers, as it should read in a message."""
        return f"POST {self.api_path}"


def _require(name: str) -> str:
    v = os.getenv(name, "").strip()
    if not v:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return v


def _optional(name: str) -> str:
    return os.getenv(name, "").strip()


#: deejay-cog runs on Lambda behind its own queue, and the API is the only
#: thing that enqueues onto it. dj-sets, live-history and music-uploads post
#: here and differ only by the mode they pass.
_DEEJAY_RUNS_PATH = "/v1/deejay/runs"

#: transcription-cog runs on Lambda behind its own queue, one file per job:
#: a sweep of the folder does not fit in one invocation. Both wcs-notes and
#: voice-notes post here, once per file, and differ only by mode.
_TRANSCRIPTION_RUNS_PATH = "/v1/transcription/runs"


#: Watchers that run only when their folder is set, each with the variable
#: holding it. Unset, the watcher is left out of ``get_watchers()``, and a
#: tick that names it is skipped (``disabled_watchers()``) rather than failed.
OPTIONAL_WATCHERS: dict[str, str] = {
    "music-uploads": "NEW_MUSIC_INPUT_FOLDER_ID",
}


#: Every name this cog's function is given, with the value in effect when the
#: name is empty: its own folder ids and Healthchecks values, and the names
#: miniapppolis-common-utils reads on its behalf.
_SETTINGS_DEFAULTS: dict[str, str] = {
    "CSV_SOURCE_FOLDER_ID": "",
    "GOOGLE_CREDENTIALS_JSON": "",
    "GOOGLE_DRIVE_VOICE_INBOX_FOLDER_ID": "",
    "HEALTHCHECKS_PING_KEY": "",
    "HEALTHCHECKS_URL_WATCHER": "",
    "LIVE_HISTORY_FOLDER_ID": "",
    "LOGGING_LEVEL": "INFO",
    "NEW_MUSIC_INPUT_FOLDER_ID": "",
    "NOTES_INPUT_FOLDER_ID": "",
    "SENTRY_DSN_COGS": "",
    "WATCHER_COG_API_KEY": "",
}


def effective_settings() -> dict[str, str]:
    """Every setting this cog reads, resolved now, with its default applied.

    For the startup report (``mini_app_polis.environment.log_settings``),
    which shows a value only for names on ``SETTINGS_ALLOWLIST``. Nothing is
    required here: a missing folder id is reported as unset, and still fails
    ``get_watchers()``.
    """
    return {
        name: _optional(name) or default for name, default in _SETTINGS_DEFAULTS.items()
    }


def disabled_watchers() -> dict[str, str]:
    """Optional watchers whose folder is not set, each with its variable."""
    return {name: var for name, var in OPTIONAL_WATCHERS.items() if not _optional(var)}


def get_watchers() -> list[WatcherConfig]:
    """Build watcher config from environment.

    music-uploads is optional: with ``NEW_MUSIC_INPUT_FOLDER_ID`` unset it
    is left out and every other watcher runs as usual. The rest are required.
    """
    music_folder = _optional(OPTIONAL_WATCHERS["music-uploads"])
    return [
        WatcherConfig(
            name="dj-sets",
            folder_id=_require("CSV_SOURCE_FOLDER_ID"),
            api_path=_DEEJAY_RUNS_PATH,
            parameters={"mode": "process-new-files"},
        ),
        WatcherConfig(
            name="live-history",
            folder_id=_require("LIVE_HISTORY_FOLDER_ID"),
            api_path=_DEEJAY_RUNS_PATH,
            # This folder holds the live-history sheets themselves. They
            # are modified in place and nothing removes them, so a sheet's
            # new modifiedTime is the work, not its presence.
            drained_by_downstream=False,
            parameters={"mode": "ingest-live-history"},
        ),
        *(
            [
                WatcherConfig(
                    name="music-uploads",
                    folder_id=music_folder,
                    api_path=_DEEJAY_RUNS_PATH,
                    # Claimed once per version, not as a draining inbox: in
                    # deejay-cog's off and dry-run modes a file stays here
                    # untouched, and must not be asked for again every few
                    # hours and then reported as given up. In write mode
                    # the intake moves each file out once it is handled.
                    drained_by_downstream=False,
                    parameters={"mode": "new-music"},
                )
            ]
            if music_folder
            else []
        ),
        WatcherConfig(
            name="wcs-notes",
            folder_id=_require("NOTES_INPUT_FOLDER_ID"),
            api_path=_TRANSCRIPTION_RUNS_PATH,
            per_file=True,
            parameters={"mode": "wcs-transcripts"},
        ),
        WatcherConfig(
            name="voice-notes",
            # Same env var the voicenotes sub-pipeline reads, so the
            # Doppler config holds one folder-ID value, not two.
            folder_id=_require("GOOGLE_DRIVE_VOICE_INBOX_FOLDER_ID"),
            api_path=_TRANSCRIPTION_RUNS_PATH,
            per_file=True,
            # Each voice-note run ends with the retention sweep, so this one
            # mode covers ingest and routine cleanup. `voicenotes-cleanup`
            # stays reachable through the API for an operator's manual
            # sweep but is not watcher-driven.
            parameters={"mode": "voicenotes"},
        ),
    ]
