"""
A fake Spotify client for tests: the same methods playlist.py calls on a real
spotipy client, answered from the data below, with no network.

Every call counts as one request. `fail_at=N` makes request N raise
`fail_with` instead (a Ctrl-C, a 429, a network error), to simulate a run
being interrupted at that point.

Results come in one page unless `playlist_pages` or `album_pages` give more;
next() serves the following page. Like Spotify, a page is {"items", "next"},
the only two fields playlist.py reads.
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
    def __init__(
        self,
        fail_at=None,
        fail_with=None,
        fail_on=None,
        playlists=None,
        on_request=None,
        playlist_pages=None,
        album_pages=None,
        uncredited=(),
        same_tracks_as=None,
        same_songs_as=None,
    ):
        self.request_count = 0
        # Raise `fail_with` at request number `fail_at`, or at the first request named
        # `fail_on` (a name in `calls`, e.g. "search:artist:Beta").
        self.fail_at = fail_at
        self.fail_on = fail_on
        self.fail_with = fail_with
        self.calls = []  # one name per request, in order
        self.added = []  # track URIs added to the playlist
        self.playlists = playlists if playlists is not None else []
        self.on_request = on_request  # called before each request (e.g. to move a fake clock)
        self.created = []  # keyword arguments of each playlist created
        self.covers = []  # (playlist ID, Base64 JPEG) of each cover uploaded
        # Pages of your playlists (lists of playlists); by default one page of `playlists`.
        self.playlist_pages = playlist_pages if playlist_pages is not None else [self.playlists]
        self.album_pages = album_pages or {}  # artist ID -> pages of singles
        self.uncredited = set(uncredited)  # single IDs whose tracks credit another artist
        # Single ID -> the single whose tracks it repeats (the same track URIs).
        self.same_tracks_as = same_tracks_as or {}
        # single ID -> single whose song titles it repeats, with its own track IDs (a reissue)
        self.same_songs_as = same_songs_as or {}
        self.markets = []  # (request name, market) for each call that takes a market

    def _request(self, name):
        if self.on_request:
            self.on_request()
        self.request_count += 1
        self.calls.append(name)
        failing = self.request_count == self.fail_at or (
            name == self.fail_on and self.calls.count(name) == 1
        )
        if failing:
            raise self.fail_with

    def current_user(self):
        self._request("me")
        return {"id": "me", "display_name": "Me"}

    @staticmethod
    def _page(kind, pages, index):
        following = f"{kind}:{index + 1}" if index + 1 < len(pages) else None
        return {"items": pages[index], "next": following}

    def current_user_playlists(self, limit):
        self._request("playlists")
        return self._page("playlists", self.playlist_pages, 0)

    def current_user_playlist_create(self, name, public, collaborative, description):
        self._request("create")
        self.created.append(
            {
                "name": name,
                "public": public,
                "collaborative": collaborative,
                "description": description,
            }
        )
        return {
            "id": "pl1",
            "name": name,
            "external_urls": {"spotify": "https://x/pl1"},
            "owner": {"id": "me"},
            "public": public,
        }

    def search(self, q, type, limit, market):
        self._request("search:" + q)
        self.markets.append(("search", market))
        name = q.split(":", 1)[1]
        return {"artists": {"items": ARTISTS[name]}}

    def artist_albums(self, artist_id, include_groups, country, limit):
        self._request("albums:" + artist_id)
        self.markets.append(("albums", country))
        if artist_id in self.album_pages:
            return self._page(f"albums/{artist_id}", self.album_pages[artist_id], 0)
        return {
            "items": [
                {"id": artist_id + "-old", "name": "Old", "release_date": "2020-01-01"},
                {"id": artist_id + "-new", "name": "New", "release_date": "2026"},
            ],
            "next": None,
        }

    def album_tracks(self, album_id, limit, market):
        self._request("tracks:" + album_id)
        self.markets.append(("tracks", market))
        artist_id = "someone-else" if album_id in self.uncredited else album_id.split("-")[0]
        tracks_of = self.same_tracks_as.get(album_id, album_id)
        return {
            "items": [
                {
                    "uri": f"spotify:track:{tracks_of}-{n}",
                    "name": f"{self.same_songs_as.get(album_id, tracks_of)} {n}",
                    "artists": [{"id": artist_id}],
                }
                for n in range(2)
            ]
        }

    def next(self, result):
        self._request("next")
        kind, index = result["next"].rsplit(":", 1)
        if kind == "playlists":
            return self._page(kind, self.playlist_pages, int(index))
        artist_id = kind.split("/", 1)[1]
        return self._page(kind, self.album_pages[artist_id], int(index))

    def playlist_add_items(self, playlist_id, items):
        self._request("add")
        self.added.extend(items)

    def playlist_upload_cover_image(self, playlist_id, image_b64):
        self._request("cover")
        self.covers.append((playlist_id, image_b64))
