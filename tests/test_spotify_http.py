"""
spotipy with PacedSession (modules/spotify_client.py), against a local HTTP
server standing in for the Spotify Web API: real spotipy, real requests and
urllib3, no fake client.
Checks the request playlist.py sends to add tracks, that a 429 reaches the
script instead of being retried, that server errors are retried, and the pacing
between requests.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import spotipy

from modules import spotify_client


class LocalSpotify:
    """
    A local server. `responses` maps a path prefix (e.g. "/v1/rl") to a list
    of (status, headers, body) answers, used in order; the last one repeats.
    Every request is recorded in `requests` as (method, path, parsed JSON body).
    """

    def __init__(self):
        self.responses = {}
        self.requests = []
        self.content_types = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode() if length else ""
                if self.headers.get("Content-Type") == "application/json" and raw:
                    body = json.loads(raw)
                else:
                    body = raw or None  # e.g. a Base64 image for the cover
                server.requests.append((self.command, self.path, body))
                server.content_types.append(self.headers.get("Content-Type"))

                status, headers, payload = 200, {}, {}
                for prefix, answers in server.responses.items():
                    if self.path.startswith(prefix):
                        status, headers, payload = (
                            answers.pop(0) if len(answers) > 1 else answers[0]
                        )
                        break
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = _answer  # noqa: N815 (http.server's names)

            def log_message(self, *args):
                pass  # keep test output quiet

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1/"
        threading.Thread(
            target=self.http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()

    def hits(self, prefix):
        return sum(path.startswith(prefix) for _, path, _ in self.requests)


@pytest.fixture
def server():
    local = LocalSpotify()
    yield local
    local.http.shutdown()
    local.http.server_close()


def paced_client(server, session):
    sp = spotipy.Spotify(auth="fake-token", requests_session=session)
    sp.prefix = server.url
    return sp


@pytest.fixture
def session():
    """No pacing and no retry backoff."""
    return spotify_client.PacedSession(interval=0, backoff_factor=0)


@pytest.fixture
def client(server, session):
    """spotipy pointed at the local server, sending through `session`."""
    return paced_client(server, session)


def test_add_tracks_posts_a_bare_list_to_the_items_endpoint(server, client, session):
    server.responses["/v1/playlists"] = [(201, {}, {"snapshot_id": "x"})]

    client.playlist_add_items("PL123", ["spotify:track:aaa", "spotify:track:bbb"])

    assert server.requests == [
        ("POST", "/v1/playlists/PL123/items", ["spotify:track:aaa", "spotify:track:bbb"])
    ]
    assert session.request_count == 1


def test_a_429_with_retry_after_is_not_retried(server, client):
    # urllib3 would otherwise sleep for the full Retry-After and try again.
    server.responses["/v1/rl"] = [
        (429, {"Retry-After": "3600"}, {"error": {"status": 429, "message": "rate limit"}})
    ]

    with pytest.raises(spotipy.SpotifyException) as error_info:
        client._get("rl")

    error = error_info.value
    assert server.hits("/v1/rl") == 1
    assert error.http_status == 429
    assert error.headers.get("Retry-After") == "3600"
    assert spotify_client.is_rate_limit(error)


def test_a_503_with_retry_after_is_not_retried(server, client):
    server.responses["/v1/down"] = [(503, {"Retry-After": "3600"}, {})]

    with pytest.raises(spotipy.SpotifyException):
        client._get("down")

    assert server.hits("/v1/down") == 1


def test_server_errors_are_retried(server, client):
    server.responses["/v1/flaky"] = [(500, {}, {}), (500, {}, {}), (200, {}, {"ok": True})]

    assert client._get("flaky") == {"ok": True}
    assert server.hits("/v1/flaky") == 3


def test_requests_are_paced(server):
    waits = []
    session = spotify_client.PacedSession(interval=30, wait=waits.append)
    sp = paced_client(server, session)

    sp._get("one")
    sp._get("two")
    sp._get("three")

    # No wait before the first request; about 30s before each of the others.
    assert len(waits) == 2
    assert all(29 < wait <= 30 for wait in waits)
    assert session.request_count == 3


def test_a_failed_request_counts_and_paces_the_next_one(server):
    server.responses["/v1/rl"] = [(429, {"Retry-After": "3600"}, {})]
    waits = []
    session = spotify_client.PacedSession(interval=30, wait=waits.append)
    sp = paced_client(server, session)

    with pytest.raises(spotipy.SpotifyException):
        sp._get("rl")
    sp._get("next")

    assert session.request_count == 2
    assert len(waits) == 1


def test_no_pacing_never_waits(server):
    waits = []
    session = spotify_client.PacedSession(interval=0, wait=waits.append)
    sp = paced_client(server, session)

    sp._get("one")
    sp._get("two")

    assert waits == []
    assert session.request_count == 2


def test_the_cover_is_put_as_base64_jpeg(server, client):
    server.responses["/v1/playlists"] = [(202, {}, {})]

    client.playlist_upload_cover_image("PL123", "aGVsbG8=")

    assert server.requests == [("PUT", "/v1/playlists/PL123/images", "aGVsbG8=")]
    assert server.content_types == ["image/jpeg"]
