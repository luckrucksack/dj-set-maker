"""Last.fm transport, paging, and store — tested without touching the network.

The fake transport is the point: a sync is a loop that talks to somebody else's server 221
times, and the only way to test the loop's stop conditions, its dedupe and its refusal to
accept a half-page is to make the server answer on cue.

What is *not* mocked is the parsing of a real proxy body. The PHP warning spam in
``PROXY_PREFIX`` is copied from a live response, because that is the failure this code exists
to survive: the payload is still there, behind bytes that are not JSON.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from djset.cli import main as cli_main
from djset.errors import LastfmError
from djset.lastfm import store
from djset.lastfm.commands import iso, status as lastfm_status, sync as run_sync
from djset.lastfm.client import LastfmClient
from djset.lastfm.records import Scrobble, loved_from_payload, page_attr, recent_from_payload
from djset.lastfm.transport import ProxyTransport

PROXY_PREFIX = (
    '<br />\n<b>Warning</b>:  Undefined array key "HTTP_X_REQUESTED_WITH" in '
    "<b>/var/www/html/proxy.php</b> on line <b>249</b><br />\n"
    '<br />\n<b>Deprecated</b>:  strtolower(): Passing null to parameter #1 '
    '($string) of type string is deprecated in <b>/var/www/html/proxy.php</b> on line '
    "<b>249</b><br />\n"
)


def recent_payload(tracks: list[dict], *, total: int, page: int, per_page: int = 200):
    return {
        "recenttracks": {
            "track": tracks,
            "@attr": {"user": "testuser", "totalPages": str(total), "page": str(page),
                      "perPage": str(per_page)},
        }
    }


def loved_payload(tracks: list[dict], *, total: int, page: int = 1, per_page: int = 200):
    return {
        "lovedtracks": {
            "track": tracks,
            "@attr": {"user": "testuser", "totalPages": str(total), "page": str(page),
                      "perPage": str(per_page)},
        }
    }


def recent_track(artist: str, name: str, uts: int, album: str = "An Album") -> dict:
    return {
        "artist": {"mbid": "", "#text": artist},
        "album": {"mbid": "", "#text": album},
        "name": name,
        "url": f"https://www.last.fm/music/{artist}/_/{name}",
        "date": {"uts": str(uts), "#text": "whenever"},
        "image": [{"size": "small", "#text": "https://img/x.png"}],
    }


def loved_track(artist: str, name: str, uts: int = 1_500_000_000) -> dict:
    return {
        "artist": {"url": "u", "name": artist, "mbid": ""},
        "name": name,
        "url": f"https://www.last.fm/music/{artist}/_/{name}",
        "date": {"uts": str(uts), "#text": "whenever"},
        "image": [{"size": "small", "#text": "https://img/x.png"}],
    }


class FakeTransport:
    """Answers pages on cue, and records exactly what was asked for."""

    name = "fake"

    def __init__(self, *, recent: list[dict] | None = None, loved: list[dict] | None = None,
                 per_page: int = 200) -> None:
        self.recent = recent or []
        self.loved = loved or []
        self.per_page = per_page
        self.calls: list[tuple[str, dict[str, str]]] = []

    def call(self, method: str, params: dict[str, str]) -> dict:
        self.calls.append((method, dict(params)))
        page = int(params.get("page", 1))
        if method == "user.getRecentTracks":
            # Last.fm returns the newest play first; the fake has to as well, or a test can
            # pass while the real paging order is wrong.
            items = sorted(self.recent, key=lambda t: int(t["date"]["uts"]), reverse=True)
            total = len(items)
            return recent_payload(
                items[(page - 1) * self.per_page: page * self.per_page],
                total=max(1, -(-total // self.per_page)), page=page,
                per_page=self.per_page,
            )
        if method == "user.getLovedTracks":
            items, total = self.loved, len(self.loved)
            return loved_payload(
                items[(page - 1) * self.per_page: page * self.per_page],
                total=max(1, -(-total // self.per_page)), page=page,
                per_page=self.per_page,
            )
        raise AssertionError(f"unexpected method {method}")


@pytest.fixture()
def base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A throwaway store, and the env var that makes every default path point at it."""
    monkeypatch.setenv("DJSET_LASTFM_DIR", str(tmp_path / "lastfm"))
    return tmp_path / "lastfm"


# --- proxy transport ---------------------------------------------------------------


def test_proxy_strips_the_php_warning_spam() -> None:
    body = PROXY_PREFIX + json.dumps(
        {"status": {"http_code": 200}, "contents": recent_payload([], total=1, page=1)}
    )
    transport = ProxyTransport(opener=lambda url, timeout: body.encode())
    payload = transport.call("user.getRecentTracks", {"user": "testuser"})
    assert payload["recenttracks"]["@attr"]["totalPages"] == "1"


def test_proxy_encodes_the_inner_url_and_the_method() -> None:
    seen: list[str] = []
    body = json.dumps({"status": {"http_code": 200}, "contents": recent_payload([], total=1, page=1)})

    def opener(url: str, timeout: float) -> bytes:
        seen.append(url)
        return body.encode()

    ProxyTransport(opener=opener).call("user.getRecentTracks", {"user": "testuser", "page": "2"})
    assert "mode=json" in seen[0]
    assert "method%3Duser.getRecentTracks" in seen[0]
    assert "page%3D2" in seen[0]


def test_proxy_fails_loudly_when_there_is_no_json() -> None:
    transport = ProxyTransport(opener=lambda url, timeout: PROXY_PREFIX.encode())
    with pytest.raises(LastfmError, match="no JSON at all"):
        transport.call("user.getRecentTracks", {"user": "testuser"})


def test_proxy_fails_loudly_when_the_json_is_truncated() -> None:
    body = PROXY_PREFIX + '{"status":{"http_code":200},"contents":{"recenttr'
    transport = ProxyTransport(opener=lambda url, timeout: body.encode())
    with pytest.raises(LastfmError, match="not JSON"):
        transport.call("user.getRecentTracks", {"user": "testuser"})


def test_proxy_fails_loudly_on_bytes_after_the_json() -> None:
    body = PROXY_PREFIX + json.dumps({"status": {"http_code": 200}, "contents": {}}) + "<br />oops"
    transport = ProxyTransport(opener=lambda url, timeout: body.encode())
    with pytest.raises(LastfmError, match="unexpected bytes after the JSON"):
        transport.call("user.getRecentTracks", {"user": "testuser"})


def test_proxy_retries_a_server_error_then_reports_it() -> None:
    attempts: list[int] = []

    def opener(url: str, timeout: float) -> bytes:
        attempts.append(1)
        return json.dumps({"status": {"http_code": 503}, "contents": None}).encode()

    transport = ProxyTransport(opener=opener, attempts=3, sleep=lambda s: None)
    with pytest.raises(LastfmError, match="503"):
        transport.call("user.getRecentTracks", {"user": "testuser"})
    assert len(attempts) == 3


def test_proxy_recovers_from_one_server_error() -> None:
    bodies = [
        json.dumps({"status": {"http_code": 502}, "contents": None}).encode(),
        json.dumps({"status": {"http_code": 200},
                    "contents": recent_payload([], total=1, page=1)}).encode(),
    ]
    transport = ProxyTransport(opener=lambda url, timeout: bodies.pop(0), sleep=lambda s: None)
    assert transport.call("user.getRecentTracks", {"user": "testuser"})


def test_proxy_does_not_retry_a_refusal() -> None:
    attempts: list[int] = []

    def opener(url: str, timeout: float) -> bytes:
        attempts.append(1)
        return json.dumps({"status": {"http_code": 403}, "contents": None}).encode()

    transport = ProxyTransport(opener=opener, attempts=3, sleep=lambda s: None)
    with pytest.raises(LastfmError, match="403"):
        transport.call("user.getRecentTracks", {"user": "testuser"})
    assert len(attempts) == 1


def test_proxy_surfaces_lastfm_own_error() -> None:
    body = PROXY_PREFIX + json.dumps(
        {"status": {"http_code": 200},
         "contents": {"error": 6, "message": "User not found"}}
    )
    transport = ProxyTransport(opener=lambda url, timeout: body.encode())
    with pytest.raises(LastfmError, match="User not found"):
        transport.call("user.getRecentTracks", {"user": "nobody"})


# --- the one transport, and no key slot ---------------------------------------------


def test_an_unreachable_proxy_fails_loudly_instead_of_returning_a_short_history() -> None:
    import urllib.error

    def opener(url: str, timeout: float) -> bytes:
        raise urllib.error.URLError("nodename nor servname provided")

    transport = ProxyTransport(opener=opener, attempts=3, sleep=lambda s: None)
    with pytest.raises(LastfmError, match="gave up after 3 attempts"):
        transport.call("user.getRecentTracks", {"user": "testuser"})


def test_there_is_no_api_key_slot_anywhere_in_the_config(base: Path) -> None:
    path = store.save_config(store.Config(user="testuser"), base)
    assert "api_key" not in json.loads(path.read_text(encoding="utf-8"))


# --- records -----------------------------------------------------------------------


def test_a_scrobble_keeps_five_fields_and_drops_the_image_blobs() -> None:
    (play,) = recent_from_payload(
        recent_payload([recent_track("A", "B", 1_400_000_000)], total=1, page=1)
    )
    assert play == Scrobble(uts=1_400_000_000, artist="A", track="B", album="An Album",
                            url="https://www.last.fm/music/A/_/B")
    assert "image" not in play.to_json()


def test_now_playing_is_skipped_not_stamped_with_the_current_time() -> None:
    playing = recent_track("A", "Live", 0)
    del playing["date"]
    playing["@attr"] = {"nowplaying": "true"}
    assert recent_from_payload(recent_payload([playing], total=1, page=1)) == []


def test_loved_tracks_have_no_album_and_use_the_name_form_of_artist() -> None:
    (loved,) = loved_from_payload(loved_payload([loved_track("Fila Brazillia", "Leggy")], total=1))
    assert loved.artist == "Fila Brazillia"
    assert loved.album == ""


def test_one_hit_comes_back_as_an_object_not_a_list() -> None:
    payload = recent_payload([recent_track("A", "B", 5)], total=1, page=1)
    payload["recenttracks"]["track"] = payload["recenttracks"]["track"][0]
    assert len(recent_from_payload(payload)) == 1


def test_a_payload_without_totalpages_is_a_failure_not_a_one_page_sync() -> None:
    with pytest.raises(LastfmError, match="totalPages"):
        page_attr({"recenttracks": {"track": []}}, "recenttracks")


# --- paging ------------------------------------------------------------------------


def test_paging_walks_every_page_and_paces_itself() -> None:
    plays = [recent_track("A", f"T{i}", 1_400_000_000 + i) for i in range(5)]
    transport = FakeTransport(recent=plays, per_page=2)
    slept: list[float] = []
    client = LastfmClient(transport, "testuser", pacing=1.0, sleep=slept.append)
    got = client.recent_tracks()
    assert len(got) == 5
    assert client.calls == 3
    assert slept == [1.0, 1.0]  # between requests, never before the first


def test_paging_stops_at_the_requested_page_cap() -> None:
    plays = [recent_track("A", f"T{i}", 1_400_000_000 + i) for i in range(5)]
    client = LastfmClient(FakeTransport(recent=plays, per_page=2), "testuser", pacing=0)
    assert len(client.recent_tracks(max_pages=2)) == 4


def test_an_empty_page_before_the_end_is_an_error() -> None:
    class Truncating(FakeTransport):
        """Page 1 promises three pages; page 2 comes back empty."""

        def call(self, method: str, params: dict[str, str]) -> dict:
            page = int(params.get("page", 1))
            items = [] if page > 1 else [recent_track("A", "B", 1)]
            return recent_payload(items, total=3, page=page, per_page=1)

    client = LastfmClient(Truncating(), "testuser", pacing=0)
    with pytest.raises(LastfmError, match="came back empty"):
        client.recent_tracks()


def test_the_incremental_floor_is_sent_as_from() -> None:
    transport = FakeTransport(recent=[recent_track("A", "B", 1_500_000_000)])
    LastfmClient(transport, "testuser", pacing=0).recent_tracks(from_uts=1_400_000_000)
    assert transport.calls[0][1]["from"] == "1400000000"


def test_no_floor_means_no_from_parameter() -> None:
    transport = FakeTransport(recent=[recent_track("A", "B", 1_500_000_000)])
    LastfmClient(transport, "testuser", pacing=0).recent_tracks()
    assert "from" not in transport.calls[0][1]


def test_a_client_without_a_user_is_a_failure() -> None:
    with pytest.raises(LastfmError, match="no Last.fm username"):
        LastfmClient(FakeTransport(), "")


# --- store -------------------------------------------------------------------------


def test_appending_dedupes_on_artist_track_and_timestamp(base: Path) -> None:
    play = Scrobble(uts=1_400_000_000, artist="A", track="B", album="X")
    assert store.append_scrobbles([play], base) == (1, 0)
    assert store.append_scrobbles([play], base) == (0, 1)
    # same artist+track at a different second is a different play
    again = Scrobble(uts=1_400_000_001, artist="A", track="B", album="X")
    assert store.append_scrobbles([again], base) == (1, 0)
    assert len(store.read_scrobbles(base)) == 2


def test_the_same_play_twice_in_one_batch_is_added_once(base: Path) -> None:
    play = Scrobble(uts=1_400_000_000, artist="A", track="B")
    assert store.append_scrobbles([play, play], base) == (1, 1)


def test_a_corrupt_line_is_a_hard_error(base: Path) -> None:
    path = store.scrobbles_path(base)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"artist": "A", "track": "B", "uts": 1}\nnot json\n', encoding="utf-8")
    with pytest.raises(LastfmError, match="not a scrobble record"):
        store.read_scrobbles(base)


def test_appending_to_a_file_cut_off_mid_write_is_refused(base: Path) -> None:
    path = store.scrobbles_path(base)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"artist": "A", "track": "B", "uts": 1}', encoding="utf-8")
    with pytest.raises(LastfmError, match="does not end with a newline"):
        store.append_scrobbles([Scrobble(uts=2, artist="C", track="D")], base)


def test_the_scrobble_store_is_private(base: Path) -> None:
    store.append_scrobbles([Scrobble(uts=1_400_000_000, artist="A", track="B")], base)
    assert os.stat(store.scrobbles_path(base)).st_mode & 0o777 == 0o600


def test_loved_is_rewritten_so_it_can_shrink(base: Path) -> None:
    store.write_loved([Scrobble(uts=1, artist="A", track="B"),
                       Scrobble(uts=2, artist="C", track="D")], user="testuser", base=base)
    assert store.read_loved(base)["total"] == 2
    store.write_loved([Scrobble(uts=1, artist="A", track="B")], user="testuser", base=base)
    assert store.read_loved(base)["total"] == 1


def test_the_config_file_is_private(base: Path) -> None:
    path = store.save_config(store.Config(user="testuser"), base)
    assert os.stat(path).st_mode & 0o777 == 0o600
    assert store.load_config(base).user == "testuser"


def test_the_store_never_defaults_into_the_working_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DJSET_LASTFM_DIR", raising=False)
    repo = Path(__file__).resolve().parents[2]
    assert repo not in store.default_dir().parents
    assert store.default_dir() == Path.home() / ".local" / "share" / "djset" / "lastfm"


# --- sync --------------------------------------------------------------------------


def test_a_sync_writes_the_plays_and_the_loved_list(base: Path) -> None:
    transport = FakeTransport(
        recent=[recent_track("A", "B", 1_400_000_000), recent_track("C", "D", 1_400_000_100)],
        loved=[loved_track("E", "F")],
    )
    report = run_sync(user="testuser", base=base, transport=transport, pacing=0)
    assert report["recent"]["added"] == 2
    assert report["loved"]["count"] == 1
    assert report["scrobbles"]["count"] == 2
    assert report["scrobbles"]["earliest_uts"] == 1_400_000_000
    assert report["scrobbles"]["latest_uts"] == 1_400_000_100
    assert store.last_uts(base) == 1_400_000_100


def test_a_second_sync_asks_only_for_what_is_new_and_adds_nothing(base: Path) -> None:
    plays = [recent_track("A", "B", 1_400_000_000)]
    run_sync(user="testuser", base=base, transport=FakeTransport(recent=plays), pacing=0)

    second = FakeTransport(recent=plays)
    report = run_sync(user="testuser", base=base, transport=second, pacing=0)
    assert report["recent"]["added"] == 0
    assert report["recent"]["duplicates"] == 1
    assert second.calls[0][1]["from"] == "1400000000"
    assert report["scrobbles"]["count"] == 1


def test_a_full_sync_re_reads_everything_without_duplicating(base: Path) -> None:
    plays = [recent_track("A", "B", 1_400_000_000)]
    run_sync(user="testuser", base=base, transport=FakeTransport(recent=plays), pacing=0)
    report = run_sync(
        user="testuser", base=base, transport=FakeTransport(recent=plays), pacing=0, full=True
    )
    assert "from" not in FakeTransport(recent=plays).calls
    assert report["recent"]["added"] == 0
    assert report["scrobbles"]["count"] == 1


def test_sync_remembers_the_user_so_the_next_run_needs_no_flag(base: Path) -> None:
    run_sync(user="testuser", base=base, transport=FakeTransport(), pacing=0)
    assert store.load_config(base).user == "testuser"
    report = run_sync(base=base, transport=FakeTransport(), pacing=0)
    assert report["user"] == "testuser"


def test_a_capped_run_does_not_poison_the_incremental_floor(base: Path) -> None:
    """A smoke test writes the newest page. The next sync must not trust that as the floor.

    This is the trap that made the flag necessary: pages arrive newest-first, so a capped run
    leaves the newest play in the store. An incremental sync from there would fetch nothing
    and the missing older history would never be noticed.
    """
    plays = [recent_track("A", f"T{i}", 1_400_000_000 + i) for i in range(5)]
    run_sync(user="testuser", base=base, transport=FakeTransport(recent=plays, per_page=2),
             pacing=0, max_pages=1)
    assert store.last_uts(base) == 1_400_000_004
    assert store.load_config(base).complete is False

    second = FakeTransport(recent=plays, per_page=2)
    report = run_sync(user="testuser", base=base, transport=second, pacing=0)
    assert second.calls[0][1].get("from") is None
    assert report["scrobbles"]["count"] == 5
    assert store.load_config(base).complete is True


def test_a_sync_that_fails_halfway_does_not_mark_the_store_complete(base: Path) -> None:
    """A run that dies after the plays landed must not leave a floor the next one trusts."""

    class LovedFails(FakeTransport):
        def call(self, method: str, params: dict[str, str]) -> dict:
            if method == "user.getLovedTracks":
                raise LastfmError("loved list is down")
            return super().call(method, params)

    plays = [recent_track("A", "B", 1_400_000_000)]
    with pytest.raises(LastfmError, match="loved list is down"):
        run_sync(user="testuser", base=base, transport=LovedFails(recent=plays), pacing=0)
    assert store.load_config(base).complete is False
    assert store.load_config(base).user == "testuser"

    retry = FakeTransport(recent=plays)
    run_sync(base=base, transport=retry, pacing=0)
    assert retry.calls[0][1].get("from") is None
    assert store.load_config(base).complete is True


def test_a_completed_sync_marks_the_store_complete(base: Path) -> None:
    run_sync(user="testuser", base=base, transport=FakeTransport(), pacing=0)
    assert store.load_config(base).complete is True


def test_sync_without_a_user_says_what_to_type(base: Path) -> None:
    with pytest.raises(LastfmError, match="--user"):
        run_sync(base=base, transport=FakeTransport(), pacing=0)


def test_sync_refuses_a_client_reading_a_different_user(base: Path) -> None:
    other = LastfmClient(FakeTransport(), "somebody-else", pacing=0)
    with pytest.raises(LastfmError, match="somebody-else"):
        run_sync(user="testuser", base=base, client=other, pacing=0)


def test_status_answers_from_disk_without_the_network(base: Path) -> None:
    store.save_config(store.Config(user="testuser"), base)
    store.append_scrobbles([Scrobble(uts=1_400_000_000, artist="A", track="B")], base)
    store.write_loved([Scrobble(uts=1, artist="C", track="D")], user="testuser", base=base)
    report = lastfm_status(base=base)
    assert report["scrobbles"]["count"] == 1
    assert report["loved"]["count"] == 1
    assert report["transport"] == "proxy"
    assert report["user"] == "testuser"


def test_the_range_ignores_timestamps_that_are_not_dates(base: Path) -> None:
    """A bulk import wrote 1, 2, 3 into the timestamp field; the range must not say 1970."""
    store.append_scrobbles(
        [
            Scrobble(uts=1, artist="A", track="counter"),
            Scrobble(uts=2, artist="A", track="counter"),
            Scrobble(uts=1_400_000_000, artist="B", track="real"),
            Scrobble(uts=1_447_219_043, artist="C", track="real"),
        ],
        base,
    )
    report = lastfm_status(base=base)["scrobbles"]
    assert report["count"] == 4
    assert report["dated"] == 2
    assert report["undated"] == 2
    assert report["earliest"] == "2014-05-13T16:53:20+00:00"
    assert report["latest_uts"] == 1_447_219_043


def test_iso_is_utc_and_none_for_never() -> None:
    assert iso(0) is None
    assert iso(1_400_000_000) == "2014-05-13T16:53:20+00:00"


# --- cli ---------------------------------------------------------------------------


def test_cli_status_emits_the_envelope(base: Path) -> None:
    store.save_config(store.Config(user="testuser"), base)
    store.append_scrobbles([Scrobble(uts=1_400_000_000, artist="A", track="B")], base)
    assert cli_main(["lastfm", "status", "--json"]) == 0


def test_cli_sync_without_a_user_fails_with_the_lastfm_code(base: Path, capsys) -> None:
    assert cli_main(["lastfm", "sync", "--json"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["errors"][0]["code"] == "lastfm"


def test_cli_has_no_transport_switch_to_get_wrong(base: Path, capsys) -> None:
    """One transport means no --mode flag: an unknown flag is a usage error, not a mode."""
    assert cli_main(["lastfm", "sync", "--mode", "api"]) == 1
    assert "unrecognized arguments" in capsys.readouterr().err
