"""Generate the curated anime, character and Spotify card for FarnamFo.

Uses public AniList metadata and cover art, plus the selected Spotify cover
thumbnails. No Spotify audio, user account, token or private watch history.
Run from the repository root: python3 scripts/render_favorites.py
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import html
import hashlib
import os
import tempfile
import json
import re
import shutil
import subprocess
from functools import lru_cache
import textwrap
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT = "FarnamFo-profile-favorites/1.0"
CACHE = Path(os.environ.get("FAVORITES_CACHE") or tempfile.mkdtemp(prefix="profile-media-"))
CACHE.mkdir(parents=True, exist_ok=True)
ANIMES = [
    ("Tokyo Ghoul", 2014, "A student caught between humanity and the world of ghouls."),
    ("Dororo", 2019, "A swordsman and a young companion travel through a demon-haunted land."),
]
CHARACTERS = [
    ("Ken Kaneki", "Ken Kaneki", "Tokyo Ghoul"),
    ("Lucy", "Lucyna Kushinada", "Cyberpunk"),
    ("Reze", "Reze", "Chainsaw Man"),
    ("Satoru Gojo", "Satoru Gojou", "Jujutsu Kaisen"),
    ("Hyakkimaru", "Hyakkimaru", "Dororo"),
    ("Mio", "Mio", "Dororo"),
    ("Touka Kirishima", "Touka Kirishima", "Tokyo Ghoul"),
    ("Guts", "Guts", "Berserk"),
    ("Thorfinn", "Thorfinn Karlsefni", "Vinland Saga"),
    ("Shogo Makishima", "Shougo Makishima", "Psycho-Pass"),
    ("Itachi Uchiha", "Itachi Uchiha", "Naruto"),
    ("Obito Uchiha", "Tobi", "Naruto"),
    ("Re-l Mayer", "Re-l Mayer", "Ergo Proxy"),
    ("Cutthroat", "Cutthroat", "Akudama Drive"),
    ("Manjiro Sano (Mikey)", "Manjirou Sano", "Tokyo Revengers"),
    ("Denji", "Denji", "Chainsaw Man"),
    ("Suguru Geto", "Suguru Getou", "Jujutsu Kaisen"),
    ("Yuji Itadori", "Yuuji Itadori", "Jujutsu Kaisen"),
    ("Rudo Surebrec", "Rudo", "Gachiakuta"),
    ("Uta", "Uta", "Tokyo Ghoul"),
    ("Itori", "Itori", "Tokyo Ghoul"),
    ("Mima Kirigoe", "Mima Kirigoe", "Perfect Blue"),
]
TRACKS = [
    ("Nefrine13", "Amin Tijay, Lil Deafo, !Leo", "40Bc6U3vxP4SacSlP1s6Jz", "ab67616d0000b273d4343f9fac1ad1dc47add4b5"),
    ("Sailor Song", "Gigi Perez", "2262bWmqomIaJXwCRHr13j", "ab67616d0000b273e6065f209e0a01986206bd53"),
    ("Lahze Akhar", "Aliz, Farnaam", "19mBuRDGX7dQQ2YbBn60DN", "ab67616d0000b2735c444f86c6b97bfa9f048d24"),
    ("her", "JVKE", "6G9YlbU3ByPJQvOFDRdwyM", "ab67616d0000b273a0934c15232680a3afc9da6e"),
    ("Options", "Cameron Whitcomb", "2mqAwLuAZBIVEAOaDTScEm", "ab67616d0000b27372eb0e312f95b00c528a91c3"),
    ("Glimpse of Us", "Joji", "0IsWK5uQeov0LeiXogjaFJ", "ab67616d0000b273746818eaf837f1bef2ee204a"),
    ("The Winner Takes It All", "ABBA", "3oEkrIfXfSh9zGnE7eBzSV", "ab67616d0000b2734d08fc99eff4ed52dfce91fa"),
    ("Heartless", "Kanye West", "4EWCNWgDS8707fNSZ1oaA5", "ab67616d0000b273346d77e155d854735410ed18"),
    ("in the pool", "kensuke ushio", "7bUyB6btwXllCHQhNBWZ2C", "ab67616d0000b27301a0157b95a68495be9afc80"),
]
FALLBACKS = {
    "Lucy": "Lucy",
    "Satoru Gojo": "Satoru Gojo",
    "Shogo Makishima": "Shogo Makishima",
    "Manjiro Sano (Mikey)": "Manjiro Sano",
    "Suguru Geto": "Suguru Geto",
    "Yuji Itadori": "Yuji Itadori",
    "Rudo Surebrec": "Rudo Surebrec",
}

def fetch(url, data=None, accept="*/*"):
    headers = {"User-Agent": AGENT, "Accept": accept}
    payload = None
    if data is not None:
        headers["Content-Type"] = "application/json"
        payload = json.dumps(data).encode()
    key = hashlib.sha256(url.encode() + (payload or b"")).hexdigest()
    cached = CACHE / key
    mime_file = CACHE / (key + ".mime")
    if cached.exists() and mime_file.exists():
        return cached.read_bytes(), mime_file.read_text()
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=payload, headers=headers), timeout=30) as f:
                raw, mime = f.read(), f.headers.get_content_type()
                cached.write_bytes(raw)
                mime_file.write_text(mime)
                return raw, mime
        except urllib.error.HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise
            delay = int(error.headers.get("Retry-After", "5" if error.code != 429 else "60"))
            time.sleep(max(delay, 1))
        except (urllib.error.URLError, TimeoutError):
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError(url)

def graphql(query):
    raw, _ = fetch("https://graphql.anilist.co", {"query": query}, "application/json")
    result = json.loads(raw)
    if result.get("errors"):
        raise RuntimeError(result["errors"])
    return result["data"]

def normalized(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())

def matches_series(candidate, series):
    needle = normalized(series)
    return any(needle in normalized(title)
               for item in candidate.get("media", {}).get("nodes", [])
               for title in item.get("title", {}).values() if title)

def character_candidates(names):
    fields = "name { full alternative } image { medium large } siteUrl media(perPage: 25) { nodes { title { romaji english } } }"
    parts = [f"c{i}: Page(perPage: 20) {{ characters(search: {json.dumps(name)}) {{ {fields} }} }}" for i, name in enumerate(names)]
    result = graphql("query { " + " ".join(parts) + " }")
    return [result[f"c{i}"]["characters"] for i in range(len(names))]

def choose(candidates, search, series):
    qualified = [c for c in candidates if matches_series(c, series)]
    if not qualified:
        return None
    return max(qualified, key=lambda c: 2 * (normalized(c["name"]["full"]) == normalized(search)) +
               int(any(normalized(a) == normalized(search) for a in c["name"].get("alternative", []))))

@lru_cache(maxsize=64)
def image_data(url):
    raw, mime = fetch(url, accept="image/*")
    if not mime.startswith("image/") or len(raw) > 4_000_000:
        raise ValueError(f"Unexpected image response: {mime} ({len(raw)} bytes)")
    # Keep the SVG lightweight without sacrificing 2x thumbnail resolution.
    if shutil.which("magick") and mime in ("image/png", "image/jpeg", "image/webp"):
        converted = subprocess.run(["magick", "-", "-resize", "160x160>", "-strip", "-background", "white", "-alpha", "remove", "-quality", "85", "jpeg:-"], input=raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        if converted.returncode == 0 and 0 < len(converted.stdout) < len(raw):
            raw, mime = converted.stdout, "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(raw).decode()

def esc(value):
    return html.escape(str(value), quote=True)

def text(x, y, value, cls="normal", weight=None):
    weight_attr = f' font-weight="{weight}"' if weight else ""
    return f'<text x="{x}" y="{y}" class="{cls}"{weight_attr}>{esc(value)}</text>'

def photo(x, y, w, h, url, label, i):
    return (f'<g data-label="{esc(label)}"><title>{esc(label)}</title>'
            f'<clipPath id="crop{i}"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="5"/></clipPath>'
            f'<image x="{x}" y="{y}" width="{w}" height="{h}" preserveAspectRatio="xMidYMid slice" clip-path="url(#crop{i})" href="{image_data(url)}" />'
            '</g>')

def main():
    anime_data = []
    for name, year, description in ANIMES:
        fields = "title { romaji english } coverImage { medium large } seasonYear episodes averageScore genres siteUrl"
        row = graphql(f"query {{ Media(search: {json.dumps(name)}, type: ANIME, seasonYear: {year}) {{ {fields} }} }}")["Media"]
        anime_data.append((name, description, row))
    character_data = []
    for start in range(0, len(CHARACTERS), 4):
        chunk = CHARACTERS[start:start+4]
        data = character_candidates([entry[1] for entry in chunk])
        for (display, search, series), candidates in zip(chunk, data):
            selected = choose(candidates, search, series)
            if not selected and display in FALLBACKS:
                alternate = FALLBACKS[display]
                selected = choose(character_candidates([alternate])[0], alternate, series)
            if not selected:
                raise RuntimeError(f"No verified character for {display} ({series}); candidates: {[c['name']['full'] for c in candidates]}")
            print(f"{display} -> {selected['name']['full']} ({series})", flush=True)
            character_data.append((display, series, selected))
    urls = [row["coverImage"]["medium"] for _, _, row in anime_data] + [row["image"]["medium"] for _, _, row in character_data] + ["https://i.scdn.co/image/" + cover for _, _, _, cover in TRACKS]
    with ThreadPoolExecutor(max_workers=5) as pool:
        for _ in pool.map(image_data, urls):
            pass
    print(f"Verified {len(urls)} artwork images", flush=True)
    # The card uses the same stacked arrangement as the reference profile.
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="390" height="664" viewBox="0 0 390 664" role="img" aria-labelledby="heading desc">',
             '<title id="heading">FarnamFo — favorite anime, characters and Spotify tracks</title>',
             '<desc id="desc">Two favorite anime, 22 favorite characters, and nine Spotify songs selected by Farnam Fotouhi.</desc>',
             '<style>text{font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Arial,sans-serif}.heading{font-size:13px;font-weight:600;fill:#0969da}.normal{font-size:10px;fill:#24292f}.muted{font-size:9px;fill:#57606a}.title{font-size:11px;font-weight:600;fill:#0969da}.song{font-size:11px;font-weight:600;fill:#24292f}@media(prefers-color-scheme:dark){.heading,.title{fill:#58a6ff}.normal,.song{fill:#c9d1d9}.muted{fill:#8b949e}}</style>',
             text(14, 18, "▣  AniList", "heading"),
             text(14, 32, "Personal favorites · curated by Farnam", "muted"),
             text(24, 53, "☷  Favorite anime", "heading")]
    for i, (name, description, row) in enumerate(anime_data):
        y = 62 + i * 74
        parts.append(photo(24, y, 42, 62, row["coverImage"]["medium"], name, f"a{i}"))
        parts.append(text(75, y+11, name, "title"))
        details = f'Anime  ·  {row["seasonYear"]}  ·  {row["averageScore"]}%  ·  {row["episodes"]} episodes'
        parts.append(text(75, y+24, details, "muted"))
        genres = ", ".join(row["genres"])
        if len(genres) > 58:
            genres = genres[:55].rsplit(" ", 1)[0].rstrip(",") + "…"
        parts.append(text(75, y+36, genres, "muted"))
        for j, line in enumerate(textwrap.wrap(description, 53)[:2]):
            parts.append(text(75, y+48+j*11, line, "normal"))
    parts.append(text(24, 221, "♡  Favorite characters", "heading"))
    for i, (name, series, row) in enumerate(character_data):
        x, y = 14+(i%11)*33, 229+(i//11)*49
        parts.append(photo(x, y, 30, 45, row["image"]["medium"], f"{name} · {series}", f"c{i}"))
    parts.append(text(14, 340, "▶  Suggested tracks", "heading"))
    parts.append(text(14, 354, "From Spotify · 9 personal recommendations", "muted"))
    for i, (name, artist, track_id, cover) in enumerate(TRACKS):
        y = 364 + 32*i
        parts.append(photo(24, y, 27, 27, "https://i.scdn.co/image/" + cover, name, f"t{i}"))
        parts.append(text(59, y+11, name, "song"))
        parts.append(text(59, y+23, artist, "muted"))
    parts.append("</svg>")
    output = "\n".join(parts) + "\n"
    (ROOT / "favorite-media.svg").write_text(output, encoding="utf-8")
    page = ["# Farnam's favorites", "", "## Anime", ""]
    page += [f"- [{name}]({row['siteUrl']}) ({row['seasonYear']})" for name, _, row in anime_data]
    page += ["", "## Characters", ""]
    page += [f"- [{name}]({row['siteUrl']}) — {series}" for name, series, row in character_data]
    page += ["", "## Spotify recommendations", ""]
    page += [f"{i+1}. [{name}](https://open.spotify.com/track/{track_id}) — {artist}" for i,(name, artist, track_id,_) in enumerate(TRACKS)]
    page += ["", "Anime and character metadata/artwork from [AniList](https://anilist.co/). Track artwork and links from [Spotify](https://open.spotify.com/).", ""]
    (ROOT / "favorites.md").write_text("\n".join(page), encoding="utf-8")
    print(f"Generated {len(anime_data)} anime, {len(character_data)} characters, {len(TRACKS)} tracks ({len(output):,} SVG characters).")

if __name__ == "__main__":
    main()
