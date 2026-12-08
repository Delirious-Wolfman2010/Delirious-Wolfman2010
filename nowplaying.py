import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


README_FILE = Path(os.environ.get("README_FILE", "README.md"))
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_API_URL = "https://api.spotify.com/v1"
SPOTIFY_HOME_URL = "https://open.spotify.com/"


def required_env(name: str) -> str:
    """Return a required environment variable or raise a useful error."""
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(
            f"Missing required environment variable: {name}. "
            "Add it to the repository's GitHub Actions secrets."
        )
    return value


def request_json(url: str, headers=None, data=None):
    """Make an HTTP request and decode a JSON response, if one is returned."""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "GitHub-Spotify-Now-Playing/1.0", **(headers or {})},
        data=data,
        method="POST" if data is not None else "GET",
    )

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            # Spotify uses HTTP 204 when there is no currently playing item.
            if response.status == 204:
                return None

            content = response.read().decode("utf-8")
            if not content:
                return None

            try:
                return json.loads(content)
            except json.JSONDecodeError as error:
                raise RuntimeError(
                    f"Spotify returned an invalid JSON response for {url}."
                ) from error

    except urllib.error.HTTPError as error:
        details = error.read().decode("utf-8", errors="replace").strip()

        if error.code == 204:
            return None

        if error.code == 403:
            if "/currently-playing" in url:
                scope_help = (
                    "The Spotify token needs the "
                    "'user-read-currently-playing' scope."
                )
            elif "/recently-played" in url:
                scope_help = (
                    "The Spotify token needs the 'user-read-recently-played' "
                    "scope. Re-authorize the Spotify app and create a new "
                    "refresh token with that scope."
                )
            else:
                scope_help = "Check that your Spotify app has the required permissions."

            raise RuntimeError(
                f"Spotify returned HTTP 403. {scope_help} Response: {details}"
            ) from error

        if error.code == 429:
            retry_after = error.headers.get("Retry-After", "an unspecified interval")
            raise RuntimeError(
                "Spotify rate-limited the request (HTTP 429). "
                f"Retry after {retry_after} seconds."
            ) from error

        raise RuntimeError(
            f"Spotify API returned HTTP {error.code} for {url}: "
            f"{details or error.reason}"
        ) from error

    except urllib.error.URLError as error:
        raise RuntimeError(
            f"Could not reach Spotify ({error.reason}). Check the network connection."
        ) from error


def get_access_token() -> str:
    """Exchange the stored refresh token for a short-lived access token."""
    client_id = required_env("SPOTIFY_CLIENT_ID")
    client_secret = required_env("SPOTIFY_CLIENT_SECRET")
    refresh_token = required_env("SPOTIFY_REFRESH_TOKEN")

    credentials = f"{client_id}:{client_secret}"
    encoded_credentials = base64.b64encode(
        credentials.encode("utf-8")
    ).decode("ascii")

    body = urllib.parse.urlencode(
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
    ).encode("utf-8")

    result = request_json(
        SPOTIFY_TOKEN_URL,
        headers={
            "Authorization": f"Basic {encoded_credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data=body,
    )

    if not isinstance(result, dict) or not result.get("access_token"):
        raise RuntimeError("Spotify did not return an access token.")

    return result["access_token"]


def get_track(access_token: str):
    """Return (track_or_episode, playback_state)."""
    headers = {"Authorization": f"Bearer {access_token}"}

    current = request_json(
        f"{SPOTIFY_API_URL}/me/player/currently-playing",
        headers=headers,
    )

    if isinstance(current, dict) and current.get("item"):
        state = "playing" if current.get("is_playing", False) else "paused"
        return current["item"], state

    recent = request_json(
        f"{SPOTIFY_API_URL}/me/player/recently-played?limit=1",
        headers=headers,
    )

    items = recent.get("items", []) if isinstance(recent, dict) else []
    if items:
        recent_item = items[0]
        track = recent_item.get("track") or recent_item.get("item")
        if track:
            return track, "recent"

    return None, "none"


def clean_text(value) -> str:
    """Flatten untrusted metadata to one line before putting it in Markdown."""
    return re.sub(r"\s+", " ", str(value or "")).strip()


def escape_markdown(value: str) -> str:
    """Escape Markdown syntax characters in Spotify-provided text."""
    value = clean_text(value)
    return re.sub(
        r"([\\`*_{}\[\]()#+\-.!|<>])",
        lambda match: "\\" + match.group(1),
        value,
    )


def safe_spotify_url(track) -> str:
    """Only allow HTTPS links hosted on Spotify's official open.spotify.com domain."""
    external_urls = track.get("external_urls", {})
    candidate = external_urls.get("spotify", SPOTIFY_HOME_URL)
    if not isinstance(candidate, str):
        return SPOTIFY_HOME_URL

    parsed = urllib.parse.urlparse(candidate)
    if parsed.scheme != "https" or parsed.hostname != "open.spotify.com":
        return SPOTIFY_HOME_URL

    return candidate


def format_track(track, playback_state: str) -> str:
    if not track:
        return "Nothing is playing right now."

    name = escape_markdown(track.get("name", "Unknown title"))

    artists = track.get("artists") or []
    artist_names = [
        clean_text(artist.get("name"))
        for artist in artists
        if isinstance(artist, dict) and artist.get("name")
    ]

    # Episodes do not have an artists array; use the show's publisher instead.
    if not artist_names:
        show = track.get("show") or {}
        publisher = show.get("publisher") if isinstance(show, dict) else None
        artist_names = [clean_text(publisher)] if publisher else ["Unknown artist"]

    artist_text = escape_markdown(", ".join(artist_names))
    spotify_url = safe_spotify_url(track)

    labels = {
        "playing": "Currently playing",
        "paused": "Paused",
        "recent": "Recently played",
    }
    prefix = labels.get(playback_state, "Spotify")

    return f"**{prefix}:** [{name} — {artist_text}]({spotify_url})"


def update_readme(status: str) -> None:
    """Replace the text between the README's Spotify markers."""
    if not README_FILE.is_file():
        raise RuntimeError(f"Could not find {README_FILE}. Run the script from the repository root.")

    readme = README_FILE.read_text(encoding="utf-8")
    pattern = re.compile(r"(<!-- SPOTIFY -->).*?(<!-- END_SPOTIFY -->)", re.DOTALL)
    matches = list(pattern.finditer(readme))

    if len(matches) != 1:
        raise RuntimeError(
            "Expected exactly one Spotify marker pair in README.md: "
            "<!-- SPOTIFY --> and <!-- END_SPOTIFY -->."
        )

    updated = pattern.sub(
        lambda match: f"{match.group(1)}\n{status}\n{match.group(2)}",
        readme,
        count=1,
    )

    if updated != readme:
        # Write to a temporary file first so an interrupted write does not truncate README.md.
        temporary_file = README_FILE.with_name(README_FILE.name + ".tmp")
        temporary_file.write_text(updated, encoding="utf-8")
        temporary_file.replace(README_FILE)


def main() -> None:
    print("Connecting to Spotify...")
    access_token = get_access_token()

    print("Retrieving listening activity...")
    track, playback_state = get_track(access_token)
    status = format_track(track, playback_state)

    print(status)
    update_readme(status)
    print("README updated successfully.")


if __name__ == "__main__":
    main()
