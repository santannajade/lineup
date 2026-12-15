import os
import spotipy
import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv
from spotipy.cache_handler import CacheFileHandler
from spotipy.oauth2 import SpotifyPKCE


# Folder this script lives in. .env and relative cache paths resolve from here,
# not from the folder the script is run from.
SCRIPT_DIR = Path(__file__).resolve().parent

# Defaults for every setting. .env.example mirrors these values.
DEFAULT_CLIENT_ID = "SPOTIFY_CLIENT_ID"  # placeholder; must be replaced in .env
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888"
DEFAULT_CACHE_PATH = ".cache"
DEFAULT_TRACK_LIMIT_PER_ARTIST = 3


@dataclass(frozen=True)
class Config:
    client_id: str
    redirect_uri: str
    cache_path: Path
    track_limit_per_artist: int


def load_config():
    """
    Read settings from festival-ocr/.env (if present) and the environment.
    Variables already set in the shell take precedence over .env.
    """

    load_dotenv(SCRIPT_DIR / ".env")

    client_id = os.getenv("SPOTIFY_CLIENT_ID", DEFAULT_CLIENT_ID).strip()
    if not client_id or client_id == DEFAULT_CLIENT_ID:
        print(
            "Error: SPOTIFY_CLIENT_ID is not set.\n"
            f"Add your Spotify app's client ID to {SCRIPT_DIR / '.env'}\n"
            "(create an app at https://developer.spotify.com/dashboard)."
        )
        sys.exit(1)

    redirect_uri = os.getenv("SPOTIFY_REDIRECT_URI", DEFAULT_REDIRECT_URI).strip()

    cache_path = Path(
        os.getenv("SPOTIFY_CACHE_PATH", DEFAULT_CACHE_PATH)
    ).expanduser()
    if not cache_path.is_absolute():
        cache_path = SCRIPT_DIR / cache_path

    raw_limit = os.getenv(
        "TRACK_LIMIT_PER_ARTIST", str(DEFAULT_TRACK_LIMIT_PER_ARTIST)
    )
    try:
        track_limit_per_artist = int(raw_limit)
    except ValueError:
        track_limit_per_artist = 0
    if track_limit_per_artist < 1:
        print(
            f"Error: TRACK_LIMIT_PER_ARTIST must be a positive whole number, "
            f"got '{raw_limit}'."
        )
        sys.exit(1)

    return Config(
        client_id=client_id,
        redirect_uri=redirect_uri,
        cache_path=cache_path,
        track_limit_per_artist=track_limit_per_artist,
    )


def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Create a Spotify playlist from a list of artists."
    )

    parser.add_argument(
        "--playlist",
        type=str,
        required=True,
        help="Spotify playlist name."
    )

    parser.add_argument(
        "--artists",
        type=Path,
        required=True,
        help="Path to a newline-delimited text file containing artist names."
    )

    return parser.parse_args()


def initialize_spotify(config):
    SCOPE = "user-library-read playlist-modify-private playlist-read-private"

    # Initialize OAuth / PKCE authentication.
    # The login token is saved to config.cache_path and reused on later runs.
    auth_manager = SpotifyPKCE(
        client_id=config.client_id,
        redirect_uri=config.redirect_uri,
        scope=SCOPE,
        cache_handler=CacheFileHandler(cache_path=str(config.cache_path))
    )

    # Initialize Spotify client
    sp = spotipy.Spotify(auth_manager=auth_manager)

    # Verify authentication
    user = sp.current_user()

    print(f"Successfully authenticated as: {user['display_name']}")
    print(f"Spotify user ID: {user['id']}")

    return sp



def get_or_create_playlist(sp, playlist_name, description=""):
    """
    Find an existing playlist by exact name.
    Create it if no matching playlist exists.

    Returns the playlist object.
    """

    user = sp.current_user()
    user_id = user["id"]

    print(f"Looking for playlist: {playlist_name}")

    # Retrieve all playlists belonging to or followed by the user.
    playlists = sp.current_user_playlists(limit=50)

    while playlists:
        for playlist in playlists["items"]:
            if playlist["name"].strip().casefold() == playlist_name.strip().casefold():
                print(f"Found existing playlist: {playlist_name}")
                print(f"Playlist URL: {playlist['external_urls']['spotify']}")
                return playlist

        # Fetch the next page, if one exists.
        if playlists["next"]:
            playlists = sp.next(playlists)
        else:
            break

    # No matching playlist found. Create one.
    print(f"Playlist not found. Creating: {playlist_name}")

    playlist = sp.current_user_playlist_create(
        name=playlist_name,
        public=False,
        collaborative=False,
        description=description
    )

    print(f"Created playlist: {playlist_name}")
    print(f"Playlist URL: {playlist['external_urls']['spotify']}")

    return playlist

def add_latest_singles(sp, artist, playlist_id, singles_to_get=5, market="US"):
    """
    Add tracks from an artist's most recent Spotify singles.

    `artist` is the artist object returned by Spotify search.
    """

    artist_id = artist["id"]
    artist_name = artist["name"]

    print(f"\nFinding latest singles for {artist_name}...")

    # Retrieve all single releases
    results = sp.artist_albums(
        artist_id,
        album_type="single",
        country=market,
        limit=3
    )

    singles = {}

    while results:
        for album in results["items"]:
            # Deduplicate releases by Spotify album ID
            singles[album["id"]] = album

        if results["next"]:
            results = sp.next(results)
        else:
            break

    if not singles:
        print("  No singles found.")
        return

    # Sort by release date, newest first.
    # Spotify dates can have year, month, or day precision.
    def release_date_key(album):
        parts = album["release_date"].split("-")
        parts = [int(part) for part in parts]
        return tuple((parts + [1, 1])[:3])

    latest_singles = sorted(
        singles.values(),
        key=release_date_key,
        reverse=True
    )[:singles_to_get]

    print(f"  Found {len(latest_singles)} recent singles:")

    track_uris = []

    for single in latest_singles:
        print(
            f"\n  {single['name']} "
            f"({single['release_date']})"
        )

        tracks = sp.album_tracks(
            single["id"],
            limit=50
        )

        while tracks:
            for track in tracks["items"]:
                # Only include tracks actually credited to this artist
                credited_artist_ids = {
                    a["id"] for a in track["artists"]
                }

                if artist_id not in credited_artist_ids:
                    continue

                track_uris.append(track["uri"])
                print(f"    + {track['name']}")

            if tracks["next"]:
                tracks = sp.next(tracks)
            else:
                break

    # Deduplicate while preserving order
    track_uris = list(dict.fromkeys(track_uris))

    if not track_uris:
        print("\nNo eligible tracks found.")
        return

    print(f"\nAdding {len(track_uris)} tracks to playlist...")

    # Spotify's newer API uses /items rather than /tracks.
    for i in range(0, len(track_uris), 100):
        batch = track_uris[i:i + 100]

        sp._post(
            f"playlists/{playlist_id}/items",
            payload={"uris": batch}
        )

    print(f"Successfully added {len(track_uris)} tracks!")

def create_playlist_from_artists(sp, artists, playlist_id, tracks_per_artist=5, market="US"):
    """
    Search Spotify for each artist, retrieve their top tracks,
    and add those tracks to the specified playlist.

    Exact artist matches are accepted automatically.
    Ambiguous or fuzzy matches require user confirmation.
    """

    track_uris = []
    matched_artists = []
    skipped_artists = []

    for artist_name in artists:
        print(f"\nSearching for artist: {artist_name}")

        # Search Spotify for matching artists
        results = sp.search(
            q=f"artist:{artist_name}",
            type="artist",
            limit=10,
            market=market
        )

        candidates = results["artists"]["items"]

        if not candidates:
            print(f"  No Spotify results found. Skipping.")
            skipped_artists.append(artist_name)
            continue

        # Prefer an exact case-insensitive match
        exact_matches = [
            artist for artist in candidates
            if artist["name"].strip().casefold()
            == artist_name.strip().casefold()
        ]

        if exact_matches:
            selected_artist = exact_matches[0]

        else:
            # Ask for confirmation when OCR/search results are ambiguous
            print(f"  No exact match for '{artist_name}'.")
            print("  Possible matches:")

            for index, candidate in enumerate(candidates[:5], start=1):
                print(f"    {index}. {candidate['name']}")

            print("    0. Skip artist")

            try:
                selection = int(input("  Select artist: "))
            except ValueError:
                selection = 0

            if selection < 1 or selection > min(5, len(candidates)):
                print("  Skipping artist.")
                skipped_artists.append(artist_name)
                continue

            selected_artist = candidates[selection - 1]

        artist_id = selected_artist["id"]
        spotify_artist_name = selected_artist["name"]

        print(f"  Matched: {spotify_artist_name}")

        # Retrieve artist's top tracks
        try:
            add_latest_singles(
                sp=sp,
                artist=selected_artist,
                playlist_id=playlist_id,
                singles_to_get=tracks_per_artist,
                market="US"
            )
        except Exception as e:
            print(f"  Error retrieving tracks: {e}")
            skipped_artists.append(artist_name)

    # Remove duplicate tracks while preserving order
    track_uris = list(dict.fromkeys(track_uris))

    # Spotify playlist additions support batches of up to 100 tracks
    print(f"\nAdding {len(track_uris)} tracks to playlist...")

    for i in range(0, len(track_uris), 100):
        batch = track_uris[i:i + 100]

        sp.playlist_add_items(
            playlist_id,
            batch
        )

    print("\n" + "=" * 60)
    print("PLAYLIST POPULATION COMPLETE")
    print("=" * 60)
    print(f"Artists matched: {len(matched_artists)}")
    print(f"Artists skipped: {len(skipped_artists)}")
    print(f"Tracks added: {len(track_uris)}")

    if skipped_artists:
        print("\nSkipped artists:")
        for artist in skipped_artists:
            print(f"  - {artist}")

    return track_uris

def main():
    args = parse_arguments()
    config = load_config()

    # Validate artist file
    if not args.artists.exists() or not args.artists.is_file():
        print(f"Error: Artist file not found: {args.artists}")
        sys.exit(1)

    # Read artist names (one per line)
    artists = [
        line.strip()
        for line in args.artists.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    if not artists:
        print("Error: No artist names found in file.")
        sys.exit(1)

    print(f"\nLoaded {len(artists)} artists:")
    for artist in artists:
        print(f"  - {artist}")

    # Initialize Spotify
    sp = initialize_spotify(config)

    # Find or create playlist
    playlist = get_or_create_playlist(
        sp,
        args.playlist,
        description=f"Playlist generated by ai"
    )

    print("\n" + "=" * 60)
    print("SPOTIFY PLAYLIST")
    print("=" * 60)

    print(f"Name: {playlist['name']}")
    print(f"URL: {playlist['external_urls']['spotify']}")
    print(f"ID: {playlist['id']}")
    print(f"Artists to process: {len(artists)}")
    print(f"Creating playlist: {len(artists)}")

    create_playlist_from_artists(
        sp=sp,
        artists=artists,
        playlist_id=playlist["id"],
        tracks_per_artist=config.track_limit_per_artist,
        market="US"
    )

    print(f"\nPlaylist URL: {playlist['external_urls']['spotify']}")

if __name__ == "__main__":
    main()