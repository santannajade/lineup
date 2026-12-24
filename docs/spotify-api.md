# How lineup uses Spotify

Why the Spotify side of lineup works the way it does: how it signs in, why runs are slow on
purpose, why playlists come out public, and how it picks each artist's tracks. Read this before
changing a setting, a scope or a Spotify call.

## Signing in

- **PKCE, with no client secret** (`SpotifyPKCE`). lineup is a script you run on your own
  machine, so a client secret in `.env` couldn't be kept secret. PKCE is Spotify's sign-in flow
  for apps like that, so `SPOTIFY_CLIENT_ID` is the only credential. Each person creates their
  own Spotify app and uses its client ID.
- **The redirect URI is `http://127.0.0.1:8888`** (`SPOTIFY_REDIRECT_URI`), and it must be
  registered in your app's dashboard. Spotify requires HTTPS, except on a loopback address,
  where plain HTTP is allowed with an explicit IP and a port (`http://127.0.0.1:8888` or
  `http://[::1]:8888`). A local script has no HTTPS server to redirect to, which is why the
  default is the loopback IP. `localhost` is not allowed. The URI must match a registered one
  exactly, character for character, trailing slash included. For a PKCE login on a loopback
  address Spotify lets the port differ, but keep it the same anyway.
  ([Spotify's redirect URI rules](https://developer.spotify.com/documentation/web-api/concepts/redirect_uri),
  checked 2026-12-22.)
- **The login token is saved** in `.cache` at the repo root (`SPOTIFY_CACHE_PATH`), so later
  runs don't open a browser. Treat it like a password. `make clean` deletes it, which signs you
  out.
- **Scopes** (`SCOPE` in `modules/spotify_client.py`), each for one reason:
  - `playlist-read-private`: finding an existing playlist by name includes your private ones.
  - `playlist-modify-public` and `playlist-modify-private`: adding tracks to a playlist you
    own, whichever way it's set. New playlists are public (see below), but you may have made
    one private in the app.
  - `ugc-image-upload`: setting the cover from `PHOTO`.

## Pacing and rate limits

A full lineup takes hours, on purpose.

- **One request every 30 seconds by default** (`SPOTIFY_REQUEST_INTERVAL_SECONDS`). Spotify
  doesn't publish its limits. An app in development mode, which is what a personal app is, gets
  a low one, and a 429 ("too many requests") can ask for a wait of hours. A slow run that
  finishes beats a fast one that gets locked out. `0` turns pacing off, for tests.
- **Every API call is paced**, including paging through results. Pacing lives in
  `PacedSession`, the requests session spotipy is given, so the code needs nothing beyond
  spotipy's public interface. Token refreshes go through spotipy's own session and aren't
  paced.
- **Retries.** Server errors 500, 502 and 504 are retried. 429 and 503 are never retried, and
  the wait Spotify asks for (`Retry-After`) isn't slept through, since it can be hours. The run
  saves its progress, prints when to try again and exits with code 75.
- **A rate limit applies to the whole app**, not one run, so the wait is saved in
  `.runs/.rate_limited_until`. Every run checks it first and exits without sending anything
  until it has passed.
- **A 429 without headers isn't a rate limit.** spotipy reports running out of retries on
  server errors that way.
- **One failed artist doesn't stop a run.** `artist_error_kind` in `modules/spotify_client.py`
  sorts an error by its HTTP status. A 4xx other than 401, 403 and 429 is Spotify refusing that
  artist's request, so the artist is skipped (recorded as "error") and the run carries on.
  Anything else (a 5xx, a 429 without headers, 401, 403) is about the service or the login, so
  the run stops with its progress saved, and the next run retries that artist.

## Playlists

- **New playlists are public.** Spotify's API ignores `public: false` (checked 2026-12-21), so
  asking for a private one would only mislead. You can make it private in the Spotify app
  afterwards. Playlists aren't collaborative: only you add to them.
- **An existing playlist is matched by name**, ignoring case and surrounding spaces, and it
  must be yours: Spotify only lets you add tracks to your own playlists. A playlist you follow
  with the same name stops the run before any lookups.
- **`DESCRIPTION` and `PHOTO` apply only to a playlist the run creates**, so a run never
  overwrites what you set in the app.
- **Tracks are added at the end**, in batches of 100 (Spotify's maximum per request), only
  after every artist is done. An interrupted run never leaves a half-filled playlist.
- **Covers** must be a Base64-encoded JPEG of at most 256 KB, so the photo is converted and
  shrunk to fit.
- **Descriptions** are at most 300 characters (an assumed limit, not verified against the API),
  and only letters, digits, spaces and `.,-_'!?&():/+#`. Quotes, backticks, `$` and backslashes
  get changed by the shell or make on the way in.

## Finding artists and tracks

- **`MARKET`** (default `US`) is a two-letter country code sent with every search, singles list
  and track lookup. Releases differ by country, so it decides which artists, singles and tracks
  Spotify returns. It's saved with the run: a resumed run uses the market it started with, and
  the resume prompt says so when `MARKET` has changed. Spotify's `from_token` (your account's
  country) isn't accepted.
- **Search** uses the `artist:<name>` filter, up to 10 results. An exact match, ignoring case
  and spaces, is used without asking. Otherwise you pick from the top 5 or skip, and your answer
  is saved so a resumed run doesn't ask again.
- **Tracks come from the artist's newest singles** (`TRACK_LIMIT`, default 3), because a
  festival playlist is for hearing what an artist is putting out now. Only tracks that credit
  the artist count, since singles can belong to remixers and collaborators.
- **Repeats are skipped.** Artists put a song out again on several singles (a remix alone, then
  in a remix pack), each copy with its own track ID. Within an artist, a track whose title
  (ignoring case and spaces) and set of artists match one already taken is skipped, and doesn't
  count toward `TRACK_LIMIT` (`song_key` in `modules/playlist_run.py`). Across artists, only
  track IDs are compared.
- **`SKIP_REMIXES=1`** (default off) leaves out remixes, for artists whose newest singles are
  mostly remix packs. Spotify has no remix field, so `is_remix` in `modules/playlist_run.py`
  reads the title: "remix" in the version part, after " - " or in brackets, never in the song
  name itself. Skipped remixes don't count toward `TRACK_LIMIT`. It's saved with the run, like
  `MARKET`.
- **Singles are listed 10 per page**, because only a few tracks are needed per artist and every
  request costs a paced wait. A single's tracks come in one request of up to 50, far more than a
  single has.
- **Newest first is trusted, not checked.** The API doesn't promise an order, but in practice it
  returns singles newest first. Singles are sorted newest first within each page, but pages
  aren't merged and re-sorted, since fetching every page would cost more requests.
