"""
A fake Spotify client for tests: the same methods playlist.py calls on a real
spotipy client, answered from the data below, with no network.

Every call counts as one request. `fail_at=N` makes request N raise
`fail_with` instead (a Ctrl-C, a 429, a network error), to simulate a run
being interrupted at that point.
"""

# The test lineup, one artist per line.
LINEUP = ["Alpha", "Beta", "Gamma", "Nobody", "Delta"]

# Search results per lineup name. Gamma has no exact match, so the run asks
# which artist to use; Nobody isn't on Spotify.
ARTISTS = {
    "Alpha": [{"id": "a1", "name": "Alpha"}],
    "Beta": [{"id": "b1", "name": "Beta"}],
    "Gamma": [{"id": "g1", "name": "Gamma Ray"}, {"id": "g2", "name": "Gammas"}],
    "Nobody": [],
    "Delta": [{"id": "d1", "name": "Delta"}],
}


class FakeSpotify:
    def __init__(self, fail_at=None, fail_with=None, playlists=None, on_request=None):
        self.request_count = 0
        self.fail_at = fail_at
        self.fail_with = fail_with
        self.calls = []  # one name per request, in order
        self.added = []  # track URIs added to the playlist
        self.playlists = playlists if playlists is not None else []
        self.on_request = on_request  # called before each request (e.g. to move a fake clock)
        self.created = []  # keyword arguments of each playlist created
        self.covers = []  # (playlist ID, Base64 JPEG) of each cover uploaded

    def _request(self, name):
        if self.on_request:
            self.on_request()
        self.request_count += 1
        self.calls.append(name)
        if self.fail_at is not None and self.request_count == self.fail_at:
            raise self.fail_with

    def current_user(self):
        self._request("me")
        return {"id": "me", "display_name": "Me"}

    def current_user_playlists(self, limit):
        self._request("playlists")
        return {"items": self.playlists, "next": None}

    def current_user_playlist_create(self, name, public, collaborative, description):
        self._request("create")
        self.created.append(
            {"name": name, "public": public, "collaborative": collaborative,
             "description": description}
        )
        return {
            "id": "pl1", "name": name, "external_urls": {"spotify": "https://x/pl1"},
            "owner": {"id": "me"}, "public": public,
        }

    def search(self, q, type, limit, market):
        self._request("search:" + q)
        name = q.split(":", 1)[1]
        return {"artists": {"items": ARTISTS[name]}}

    def artist_albums(self, artist_id, include_groups, country, limit):
        self._request("albums:" + artist_id)
        return {
            "items": [
                {"id": artist_id + "-old", "name": "Old", "release_date": "2020-01-01"},
                {"id": artist_id + "-new", "name": "New", "release_date": "2026"},
            ],
            "next": None,
        }

    def album_tracks(self, album_id, limit, market):
        self._request("tracks:" + album_id)
        artist_id = album_id.split("-")[0]
        return {
            "items": [
                {"uri": f"spotify:track:{album_id}-{n}", "name": f"{album_id} {n}",
                 "artists": [{"id": artist_id}]}
                for n in range(2)
            ]
        }

    def next(self, page):
        self._request("next")
        return None

    def playlist_add_items(self, playlist_id, items):
        self._request("add")
        self.added.extend(items)

    def playlist_upload_cover_image(self, playlist_id, image_b64):
        self._request("cover")
        self.covers.append((playlist_id, image_b64))
