from __future__ import annotations

from djset.analyze.base import Analyzer, Availability, measured
from djset.config import Config
from djset.errors import DecodeError
from djset.ingest.probe import probe_file
from djset.types import AnalysisContext, Attribute


class ProbeAnalyzer(Analyzer):
    name = "probe"
    version = "1.0.0"
    attrs = ("duration_s", "sample_rate", "channels", "format")
    params = {}

    def availability(self, cfg: Config) -> Availability:
        try:
            import soundfile  # noqa: F401
        except (ImportError, OSError):
            return Availability(False, "not-installed")
        return Availability(True)

    def run(self, ctx: AnalysisContext) -> dict[str, Attribute]:
        try:
            probed = probe_file(ctx.audio_path)
        except DecodeError as exc:
            raise DecodeError(
                exc.message,
                track_id=ctx.track.track_id,
                analyzer=self.name,
            ) from exc

        source = f"{self.name}:{self.version}"
        return {
            "duration_s": measured("duration_s", probed.duration_s, source),
            "sample_rate": measured("sample_rate", probed.sample_rate, source),
            "channels": measured("channels", probed.channels, source),
            "format": measured("format", probed.format, source),
        }
