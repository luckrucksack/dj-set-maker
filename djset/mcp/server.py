"""MCP server: a thin binding over `djset.mcp.engine`. No logic lives here.

There is one engine surface. Every tool below forwards to the same functions the CLI and the
desktop shell call, so the tutor cannot describe behaviour the app does not have.

Transport: stdio by default (Hermes connects this way). `--http --port 8765` adds a local
streamable-HTTP listener for the Tauri shell; it binds 127.0.0.1 only.
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys

from mcp.server.mcpserver import MCPServer

from djset.mcp import engine

INSTRUCTIONS = """\
This server is a DJ mix engine over a real SQLite library. Every answer comes from the store.

Two rules govern it:

1. Mutating calls are split. `project.sequence`, `transition.edit` return a *proposal* and
   change nothing. `project.apply` and `transition.apply` commit it. Show the proposal to the
   user before applying it — that is the point of the split.
2. `track.explain` returns the evidence chain for a value: every observation, which detector
   produced it, its confidence, which one won and by which criterion. Use it instead of
   guessing why a track reads a given key or tempo.

Errors come back as {"ok": false, "error": {"code", "message", "fix", "detail"}}. Read `fix`:
it names the valid range or the next call to make. An empty library is a normal state, not a
failure — `library.stats` returns zeros and says so.
"""

server = MCPServer(
    name="djset",
    title="DJ Set Maker",
    version="0.1.0",
    instructions=INSTRUCTIONS,
)


def _conn() -> tuple[sqlite3.Connection | None, dict | None]:
    return engine._store_or_error()


def _with_conn(fn, *args, **kwargs) -> dict:
    conn, error = _conn()
    if error:
        return error
    try:
        return fn(conn, *args, **kwargs)
    finally:
        conn.close()


@server.tool(description="Counts over the library. An empty store returns zeros, not an error.")
def library_stats() -> dict:
    return _with_conn(engine.library_stats)


@server.tool(
    description=(
        "Search the library. All filters are optional and compose: text (title/artist "
        "substring), bpm_min, bpm_max, camelot (e.g. '8A'), key (e.g. 'C major'), artist."
    )
)
def library_search(
    text: str | None = None,
    bpm_min: float | None = None,
    bpm_max: float | None = None,
    camelot: str | None = None,
    key: str | None = None,
    artist: str | None = None,
    limit: int = 50,
) -> dict:
    return _with_conn(
        engine.library_search,
        text=text,
        bpm_min=bpm_min,
        bpm_max=bpm_max,
        camelot=camelot,
        key=key,
        artist=artist,
        limit=limit,
    )


@server.tool(
    description=(
        "Why does this track read this value? Returns every live observation of one attribute "
        "(bpm, key, camelot, energy, beat_grid...), which one won, and which ranking criterion "
        "decided it. This is a database query, not a stored explanation."
    )
)
def track_explain(recording_id: str, attribute: str = "camelot") -> dict:
    return _with_conn(engine.track_explain, recording_id, attribute)


@server.tool(description="List mix projects in the library.")
def project_list() -> dict:
    return _with_conn(engine.project_list)


@server.tool(
    description=(
        "Inspect a project: ordered tracks, stored transitions, and the tempo map as it will "
        "render. Does not re-sequence."
    )
)
def project_inspect(project_id: str) -> dict:
    return _with_conn(engine.project_inspect, project_id)


@server.tool(
    description=(
        "Propose an ordered set from the library. Returns a proposal_id and changes nothing. "
        "mode is 'mood', 'energy' or 'tempo'. allow_tempo_jump=true cuts between records that "
        "do not beat-match instead of refusing."
    )
)
def project_sequence(
    mode: str = "mood",
    length: int | None = None,
    seed: int = 7,
    name: str | None = None,
    allow_tempo_jump: bool = False,
    max_bpm_jump_cents: float = 137.0,
) -> dict:
    return _with_conn(
        engine.project_sequence,
        mode=mode,
        length=length,
        seed=seed,
        name=name,
        allow_tempo_jump=allow_tempo_jump,
        max_bpm_jump_cents=max_bpm_jump_cents,
    )


@server.tool(description="Commit a sequence proposal into a real project. Returns its project_id.")
def project_apply(proposal_id: str) -> dict:
    return _with_conn(engine.project_apply, proposal_id)


@server.tool(description="Inspect one transition of a project by index.")
def transition_inspect(project_id: str, index: int) -> dict:
    return _with_conn(engine.transition_inspect, project_id, index)


@server.tool(
    description=(
        "Propose a change to one transition (kind, duration_bars, params). Returns a diff and "
        "changes nothing until transition.apply."
    )
)
def transition_edit(
    project_id: str,
    index: int,
    kind: str | None = None,
    duration_bars: float | None = None,
    params: dict | None = None,
) -> dict:
    return _with_conn(
        engine.transition_edit, project_id, index, kind=kind, duration_bars=duration_bars, params=params
    )


@server.tool(description="Commit a transition proposal.")
def transition_apply(proposal_id: str) -> dict:
    return _with_conn(engine.transition_apply, proposal_id)


@server.tool(
    description=(
        "Start a render. Returns a job_id immediately; poll render.status. formats are export "
        "targets (wav24, wav16, wav32f, aiff24, flac24, mp3_320). keylock is 'repitch' or 'stretch'."
    )
)
def mix_render(
    project_id: str,
    out: str | None = None,
    formats: list[str] | None = None,
    keylock: str | None = None,
    wait: bool = False,
) -> dict:
    return _with_conn(
        engine.mix_render, project_id, out=out, formats=formats, keylock=keylock, wait=wait
    )


@server.tool(description="Progress and measurements of a render job: LUFS, true peak, checksum.")
def render_status(job_id: str) -> dict:
    return engine.render_status(job_id)


@server.tool(description="Restore the most recent snapshot of a project. Copy-on-write.")
def undo(project_id: str) -> dict:
    return _with_conn(engine.undo, project_id)


@server.tool(description="List pending proposals that have not been applied.")
def proposals_list() -> dict:
    return engine.proposals_list()


@server.tool(
    description=(
        "Push what the user is looking at (recording_id, project_id, transition index, cursor "
        "beat) so later questions resolve against the right object."
    )
)
def context_push(
    recording_id: str | None = None,
    project_id: str | None = None,
    transition_index: int | None = None,
    cursor_beat: float | None = None,
) -> dict:
    return _with_conn(
        engine.context_push,
        {
            "recording_id": recording_id,
            "project_id": project_id,
            "transition_index": transition_index,
            "cursor_beat": cursor_beat,
        },
    )


@server.tool(description="Read the last pushed selection.")
def context_get() -> dict:
    return engine.context_get()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="djset-mcp", description=__doc__)
    parser.add_argument("--http", action="store_true", help="serve streamable HTTP instead of stdio")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)

    if args.http:
        asyncio.run(server.run_streamable_http_async(host=args.host, port=args.port))
    else:
        asyncio.run(server.run_stdio_async())
    return 0


if __name__ == "__main__":
    sys.exit(main())
