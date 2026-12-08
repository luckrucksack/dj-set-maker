"""Prove the server speaks MCP over stdio: handshake, list tools, call one for real."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

_REPO = Path(__file__).resolve().parents[1]
COMMAND = str(_REPO / "bin" / "djset-mcp")


async def main() -> int:
    env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ["HOME"],
        "DJSET_DB": os.environ.get(
            "DJSET_DB", str(Path.home() / ".local" / "share" / "djset" / "library.db")
        ),
    }
    params = StdioServerParameters(command=COMMAND, args=[], env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            info = await session.initialize()
            print(f"server: {info.server_info.name} {info.server_info.version}")
            tools = await session.list_tools()
            names = sorted(t.name for t in tools.tools)
            print(f"{len(names)} tools: {', '.join(names)}")

            stats = await session.call_tool("library_stats", {})
            payload = json.loads(stats.content[0].text)
            print("library_stats:", json.dumps(payload["data"]))

            # The teaching call, against the real store.
            search = await session.call_tool("library_search", {"limit": 1})
            first = json.loads(search.content[0].text)["data"]["tracks"][0]
            print(f"first track: {first['title']} — {first['bpm']} BPM, {first['camelot']}")

            explained = await session.call_tool(
                "track_explain", {"recording_id": first["recording_id"], "attribute": "camelot"}
            )
            d = json.loads(explained.content[0].text)["data"]
            print(f"explain camelot = {d['value']} (decided by {d['decided_by']['criterion']})")
            for obs in d["observations"]:
                print(f"  {obs['source']}: {obs['value']} conf={obs['confidence']}")

            # A track that is not in the store must be refused, not explained.
            ghost = await session.call_tool(
                "track_explain", {"recording_id": "not-a-track", "attribute": "bpm"}
            )
            print("ghost:", json.loads(ghost.content[0].text)["error"]["code"])
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
