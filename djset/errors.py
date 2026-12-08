from __future__ import annotations


class DjsetError(Exception):
    """Base error for all djset failures."""

    code: str = "internal"
    exit_code: int = 3

    def __init__(
        self,
        message: str = "",
        *,
        track_id: str | None = None,
        analyzer: str | None = None,
    ) -> None:
        self.message = message
        self.track_id = track_id
        self.analyzer = analyzer
        super().__init__(message)

    def __str__(self) -> str:
        ctx: list[str] = []
        if self.track_id is not None:
            ctx.append(f"track_id={self.track_id}")
        if self.analyzer is not None:
            ctx.append(f"analyzer={self.analyzer}")

        base = self.message or self.code
        if ctx:
            return f"{base} ({', '.join(ctx)})"
        return base


class UsageError(DjsetError):
    code: str = "usage"
    exit_code: int = 1


class DbNotFound(DjsetError):
    code: str = "db-not-found"
    exit_code: int = 1


class TrackNotFound(DjsetError):
    code: str = "track-not-found"
    exit_code: int = 1


class UnsupportedFormat(DjsetError):
    code: str = "unsupported-format"
    exit_code: int = 2


class DecodeError(DjsetError):
    code: str = "decode-error"
    exit_code: int = 2


class AudioTooLong(DjsetError):
    code: str = "audio-too-long"
    exit_code: int = 2


class ModelMissing(DjsetError):
    code: str = "model-missing"
    exit_code: int = 2


class LicenceNotAccepted(DjsetError):
    code: str = "licence-not-accepted"
    exit_code: int = 1


class UpstreamFailed(DjsetError):
    code: str = "upstream-failed"
    exit_code: int = 2


class LastfmError(DjsetError):
    """Last.fm could not be read: no transport, a refusal, or a body we cannot trust.

    Distinct from :class:`UpstreamFailed` because the fix is different — a missing API key
    or an unknown username is a configuration answer, not a retry.
    """

    code: str = "lastfm"
    exit_code: int = 2


class SchemaVersionMismatch(DjsetError):
    code: str = "schema-version"
    exit_code: int = 3


class RegistryError(DjsetError):
    code: str = "registry"
    exit_code: int = 3


class InvalidProvenance(DjsetError):
    code: str = "invalid-provenance"
    exit_code: int = 3


class ProvenanceMismatch(DjsetError):
    code: str = "provenance-mismatch"
    exit_code: int = 3


class DbCorrupt(DjsetError):
    code: str = "db-corrupt"
    exit_code: int = 3


class SequenceError(DjsetError, ValueError):
    """A set cannot be sequenced as asked: too few tracks, no tempo bridge, bad weights.

    Subclasses ValueError as well, because it *is* one: a bad argument to a pure function.
    Callers that catch ValueError keep working, and the CLI gets a real error envelope with an
    exit code instead of a traceback.
    """

    code: str = "sequence"
    exit_code: int = 1


class LibraryError(DjsetError):
    """The library catalog could not do what was asked.

    Distinct from :class:`UsageError` only in name: a caller of ``djset library`` gets the same
    exit code, but the message says which step failed — scan, identify, enrich, place — so a
    6,500-file run that stops at file 4,100 says where it stopped.
    """

    code: str = "library"
    exit_code: int = 2


class NetworkError(LibraryError):
    """A metadata source refused, timed out, or answered something we cannot trust.

    Never swallowed into a default value. A MusicBrainz 503 mid-run is a reason to stop and
    resume, not a reason to record "no match" for the next 400 files.

    ``status`` and ``body`` carry the answer when the source did answer — a 400 with an error
    body is a different thing from a timeout, and the caller needs the difference to tell a bad
    credential from a bad network.
    """

    code: str = "network"
    exit_code: int = 4

    def __init__(self, message: str, *, status: int | None = None, body: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.body = body


class CredentialError(LibraryError):
    """A source rejected the credential it was given.

    Not a per-file outcome and not a network failure: every remaining file would fail the same
    way, so the run stops and names the environment variable to fix. Recording 6,500 files as
    "unidentified" because a key was wrong would poison the quarantine list with files nobody
    actually looked at.
    """

    code: str = "credential"
    exit_code: int = 5
