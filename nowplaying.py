
import os
import re
import json
import base64
import urllib.request
import urllib.parse
import urllib.error


README_FILE = "README.md"

CLIENT_ID = os.environ["SPOTIFY_CLIENT_ID"]
CLIENT_SECRET = os.environ["SPOTIFY_CLIENT_SECRET"]
REFRESH_TOKEN = os.environ["SPOTIFY_REFRESH_TOKEN"]


def request_json(url, headers=None, data=None):
    request = urllib.request.Request(
        url,
        headers=headers or {},
        data=data
    )

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            if response.status == 204:
                return None

            content = response.read().decode("utf-8")

            if not content:
                return None

            return json.loads(content)

    except urllib.error.HTTPError as error:
        if error.code == 204:
            return None

        details = error.read().decode(
            "utf-8",
            errors="replace"
        )

        raise RuntimeError(
            f"Spotify API returned HTTP {error.code}: {details}"
        ) from error


def get_access_token():
    credentials = f"{CLIENT_ID}:{CLIENT_SECRET}"

    encoded_credentials = base64.b64encode(
        credentials.encode("utf-8")
    ).decode("ascii")

    body = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "refresh_token": REFRESH_TOKEN
    }).encode("utf-8")

    result = request_json(
        "https://accounts.spotify.com/api/token",
        headers={
            "Authorization": f"Basic {encoded_credentials}",
            "Content-Type": "application/x-www-form-urlencoded"
        },
        data=body
    )

    if not result or "access_token" not in result:
        raise RuntimeError(
            "Could not retrieve Spotify access token."
        )

    return result["access_token"]


def get_track(access_token):
    headers = {
        "Authorization": f"Bearer {access_token}"
    }

    current = request_json(
        "https://api.spotify.com/v1/me/player/currently-playing",
        headers=headers
    )

    if current and current.get("item"):
        return current["item"], True

    recent = request_json(
        "https://api.spotify.com/v1/me/player/recently-played?limit=1",
        headers=headers
    )

    if recent and recent.get("items"):
        return recent["items"][0]["track"], False

    return None, False


def escape_markdown(value):
    return re.sub(
        r"([\\`*_{}\[\]()#+\-.!|])",
        r"\\\1",
        value
    )


def format_track(track, is_playing):
    if not track:
        return "Nothing is playing right now."

    name = escape_markdown(
        track.get("name", "Unknown track")
    )

    artists = ", ".join(
        artist.get("name", "Unknown artist")
        for artist in track.get("artists", [])
    )

    artists = escape_markdown(
        artists or "Unknown artist"
    )

    spotify_url = (
        track.get("external_urls", {})
        .get("spotify", "https://open.spotify.com/")
    )

    parsed_url = urllib.parse.urlparse(spotify_url)

    if parsed_url.hostname not in (
        "open.spotify.com",
        "spotify.com",
        "www.spotify.com"
    ):
        spotify_url = "https://open.spotify.com/"

    prefix = (
        "Currently playing"
        if is_playing
        else "Recently played"
    )

    return (
        f"**{prefix}:** "
        f"[{name} — {artists}]({spotify_url})"
    )


def update_readme(status):
    with open(README_FILE, "r", encoding="utf-8") as file:
        readme = file.read()

    pattern = r"(<!-- SPOTIFY -->).*?(<!-- END_SPOTIFY -->)"

    updated, count = re.subn(
        pattern,
        lambda match: (
            match.group(1)
            + "\n"
            + status
            + "\n"
            + match.group(2)
        ),
        readme,
        count=1,
        flags=re.DOTALL
    )

    if count != 1:
        raise RuntimeError(
            "Spotify markers were not found in README.md"
        )

    with open(README_FILE, "w", encoding="utf-8") as file:
        file.write(updated)


def main():
    print("Connecting to Spotify...")

    access_token = get_access_token()

    print("Retrieving listening activity...")

    track, is_playing = get_track(access_token)

    status = format_track(track, is_playing)

    print(status)

    update_readme(status)

    print("README updated successfully.")


if __name__ == "__main__":
    main()
