#!/usr/bin/env python3
"""Pingd clip agent.

Finds popular recent gaming clips for each Pingd forum game through the official
Twitch and YouTube APIs and writes clips.json, which the app reads for Reels.

Nothing is downloaded or re-hosted: each entry points to the clip on Twitch or
YouTube and plays through that site's official embedded player (see embed/).

Runs on GitHub's scheduler (.github/workflows/curate.yml). Keys come from
GitHub Secrets as environment variables:
  TWITCH_CLIENT_ID, TWITCH_CLIENT_SECRET   (dev.twitch.tv > Your Console > Applications)
  YOUTUBE_API_KEY                          (Google Cloud > YouTube Data API v3)
A source with no keys is skipped. Standard library only.
"""

import datetime as dt
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

# The site this repo publishes on GitHub Pages. The embed pages must be served from here,
# because Twitch only plays embeds on the domain named in its "parent" setting.
PAGES_BASE = "https://youondeveteam.github.io/pingd-clips"

# Forum id (must match Forum.all in the app), the name shown in the app,
# the Twitch category name and the YouTube search words.
# "keywords": a YouTube video must mention one of these (whole words) in its title, tags or
# description, so only clips of that game get in.
GAMES = [
    {"forum": "gta6", "name": "GTA VI", "twitch": "Grand Theft Auto VI", "youtube": "GTA 6 gameplay",
     "keywords": ["gta 6", "gta vi", "gta6", "gtavi", "grand theft auto 6", "grand theft auto vi"],
     "exclude": ["gta 5", "gta v", "gta5", "gtav", "gta online", "gta 4", "gta iv", "san andreas"]},
    {"forum": "rocketleague", "name": "Rocket League", "twitch": "Rocket League", "youtube": "Rocket League gameplay",
     "keywords": ["rocket league", "rocketleague"]},
    {"forum": "bf6", "name": "Battlefield 6", "twitch": "Battlefield 6", "youtube": "Battlefield 6 gameplay",
     "keywords": ["battlefield 6", "battlefield6", "bf6", "battlefield"],
     "exclude": ["battlefield 2042", "bf2042", "2042", "battlefield 1", "bf1", "battlefield 3", "bf3",
                 "battlefield 4", "bf4", "battlefield v", "bfv", "bad company"]},
    {"forum": "mw4", "name": "Modern Warfare 4", "twitch": "Call of Duty: Modern Warfare 4", "youtube": "Modern Warfare 4 gameplay",
     "keywords": ["modern warfare 4", "mw4", "codmw4", "dmz"],
     "exclude": ["black ops", "bo2", "bo3", "bo4", "bo6", "bo7", "mw2019", "mw 2019", "cold war", "vanguard", "cod mobile", "codm"]},
    {"forum": "fortnite", "name": "Fortnite", "twitch": "Fortnite", "youtube": "Fortnite gameplay",
     "keywords": ["fortnite"]},
]

YOUTUBE_GAMING_CATEGORY = "20"   # YouTube's "Gaming" category

# Skip videos that also name another game, or that aren't gameplay (whole words, title and tags).
OTHER_GAMES = ["roblox", "minecraft", "fifa", "ea fc", "valorant", "apex", "among us", "brawl stars",
               "free fire", "pubg", "genshin", "league of legends", "overwatch", "rainbow six", "r6",
               "warframe", "destiny", "pokemon", "mario", "zelda", "sims", "subway surfers"]
NOT_GAMEPLAY = ["trend", "dance", "dancing", "prank", "irl", "real life", "reaction", "reacts", "meme",
                "edit", "edits", "asmr", "unboxing", "skit", "cosplay", "drawing", "lego", "toy", "toys",
                "music video", "lyrics", "song", "trailer", "leak", "leaks", "news", "rumor", "rumors",
                "weekly update", "patch notes", "bundle", "store", "item shop", "giveaway"]

WINDOW_HOURS = 72           # only clips from the last three days
# Twitch's clip player on iPhone always waits for a tap (no autoplay), so Twitch clips are off
# for Reels for now. Set above 0 to fetch them again.
TWITCH_PER_GAME = 6
YOUTUBE_PER_GAME = 10
PER_CREATOR = 2             # at most this many clips from one streamer or channel per game
MAX_SECONDS = 180
LANGUAGES = {"en"}
# Twitch channel labels we skip. Pingd is rated 13+; mature *games* are fine, these themes aren't.
SKIP_TWITCH_LABELS = {"SexualThemes", "DrugsIntoxication", "Gambling"}

OUTPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clips.json")


def log(message):
    print(message, file=sys.stderr)


def describe(error):
    """The error plus the service's own message (never includes our keys)."""
    if isinstance(error, urllib.error.HTTPError):
        try:
            body = error.read().decode("utf-8", "replace")[:300]
        except Exception:
            body = ""
        return f"{error} {body}".strip()
    return str(error)


def get_json(url, headers=None):
    request = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def post_form(url, fields):
    data = urllib.parse.urlencode(fields).encode()
    request = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def iso(moment):
    return moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cap_per_creator(clips, limit):
    counts = {}
    kept = []
    for clip in clips:
        key = clip["creator"].lower()
        if counts.get(key, 0) >= limit:
            continue
        counts[key] = counts.get(key, 0) + 1
        kept.append(clip)
    return kept


# MARK: Twitch

def twitch_clips(since):
    if TWITCH_PER_GAME <= 0:
        log("Twitch: turned off (TWITCH_PER_GAME = 0)")
        return []
    client_id = os.environ.get("TWITCH_CLIENT_ID", "").strip()
    secret = os.environ.get("TWITCH_CLIENT_SECRET", "").strip()
    if not client_id or not secret:
        log("Twitch: no keys, skipping")
        return None
    token = post_form("https://id.twitch.tv/oauth2/token", {
        "client_id": client_id, "client_secret": secret, "grant_type": "client_credentials",
    })["access_token"]
    headers = {"Client-Id": client_id, "Authorization": "Bearer " + token}
    helix = "https://api.twitch.tv/helix/"

    results = []
    for game in GAMES:
        try:
            found = get_json(helix + "games?" + urllib.parse.urlencode({"name": game["twitch"]}), headers)["data"]
            if not found:
                found = get_json(helix + "search/categories?" + urllib.parse.urlencode(
                    {"query": game["twitch"], "first": 1}), headers)["data"]
            if not found:
                log(f"Twitch: no category for {game['twitch']}")
                continue
            game_id = found[0]["id"]
            clips = get_json(helix + "clips?" + urllib.parse.urlencode({
                "game_id": game_id, "first": 50,
                "started_at": iso(since), "ended_at": iso(dt.datetime.now(dt.timezone.utc)),
            }), headers)["data"]
            clips = [c for c in clips
                     if c.get("language", "") in LANGUAGES and c.get("duration", 0) <= MAX_SECONDS]

            # Skip channels with labels that don't fit a 13+ app.
            ids = sorted({c["broadcaster_id"] for c in clips})
            blocked = set()
            for start in range(0, len(ids), 100):
                query = urllib.parse.urlencode([("broadcaster_id", b) for b in ids[start:start + 100]])
                for channel in get_json(helix + "channels?" + query, headers)["data"]:
                    if set(channel.get("content_classification_labels") or []) & SKIP_TWITCH_LABELS:
                        blocked.add(channel["broadcaster_id"])
            clips = [c for c in clips if c["broadcaster_id"] not in blocked]

            clips.sort(key=lambda c: c.get("view_count", 0), reverse=True)
            entries = [{
                "id": "tw_" + c["id"],
                "source": "twitch",
                "forum": game["forum"],
                "game": game["name"],
                "title": c.get("title", "").strip(),
                "creator": c.get("broadcaster_name", "").strip(),
                "url": c["url"],
                "embed": f"{PAGES_BASE}/embed/twitch.html?clip={urllib.parse.quote(c['id'])}",
                "thumb": c.get("thumbnail_url", ""),
                "views": c.get("view_count", 0),
                "duration": c.get("duration", 0),
                "at": c.get("created_at", ""),
                "vertical": False,
            } for c in clips]
            results.extend(cap_per_creator(entries, PER_CREATOR)[:TWITCH_PER_GAME])
        except (urllib.error.URLError, KeyError, ValueError) as error:
            log(f"Twitch: {game['twitch']} failed: {describe(error)}")
    return results


# MARK: YouTube

DURATION = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")


def seconds(iso_duration):
    match = DURATION.fullmatch(iso_duration or "")
    if not match:
        return 0
    hours, minutes, secs = (int(x or 0) for x in match.groups())
    return hours * 3600 + minutes * 60 + secs


def looks_english(snippet):
    """YouTube's language hint is loose, so check the video's own language tags and the title."""
    for key in ("defaultAudioLanguage", "defaultLanguage"):
        lang = (snippet.get(key) or "").lower()
        if lang and not lang.startswith("en"):
            return False
    letters = [ch for ch in snippet.get("title", "") if ch.isalpha()]
    if not letters:
        return False
    latin = sum(1 for ch in letters if ch.isascii())
    return latin / len(letters) >= 0.8


def has_word(text, words):
    return any(re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", text) for w in words)


def is_gameplay_of(snippet, game):
    """The game must be named in the title or tags; no other game and nothing that isn't gameplay."""
    text = " ".join([snippet.get("title", ""), " ".join(snippet.get("tags", []) or [])]).lower()
    text = text.replace("#", " ")
    if not has_word(text, game["keywords"]):
        return False
    if has_word(text, OTHER_GAMES + game.get("exclude", [])):
        return False
    return not has_word(text, NOT_GAMEPLAY)


def youtube_clips(since):
    key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not key:
        log("YouTube: no key, skipping")
        return None
    api = "https://www.googleapis.com/youtube/v3/"
    results = []
    for game in GAMES:
        try:
            search = get_json(api + "search?" + urllib.parse.urlencode({
                "part": "snippet", "type": "video", "videoDuration": "short", "videoEmbeddable": "true",
                "videoCategoryId": YOUTUBE_GAMING_CATEGORY,
                "order": "viewCount", "safeSearch": "strict", "relevanceLanguage": "en",
                "publishedAfter": iso(since), "q": game["youtube"], "maxResults": 40, "key": key,
            }))
            ids = [item["id"]["videoId"] for item in search.get("items", [])]
            if not ids:
                continue
            videos = get_json(api + "videos?" + urllib.parse.urlencode({
                "part": "snippet,contentDetails,statistics,status", "id": ",".join(ids), "key": key,
            }))["items"]
            entries = []
            for v in videos:
                length = seconds(v["contentDetails"].get("duration"))
                rating = v["contentDetails"].get("contentRating", {})
                if (not v["status"].get("embeddable", False) or length == 0 or length > MAX_SECONDS
                        or rating.get("ytRating") == "ytAgeRestricted" or v["snippet"].get("liveBroadcastContent") != "none"
                        or not looks_english(v["snippet"])
                        or v["snippet"].get("categoryId") != YOUTUBE_GAMING_CATEGORY
                        or not is_gameplay_of(v["snippet"], game)):
                    continue
                snippet = v["snippet"]
                thumbs = snippet.get("thumbnails", {})
                thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
                entries.append({
                    "id": "yt_" + v["id"],
                    "source": "youtube",
                    "forum": game["forum"],
                    "game": game["name"],
                    "title": html.unescape(snippet.get("title", "")).strip(),
                    "creator": html.unescape(snippet.get("channelTitle", "")).strip(),
                    "url": "https://www.youtube.com/shorts/" + v["id"],
                    "embed": f"{PAGES_BASE}/embed/youtube.html?v={v['id']}",
                    "thumb": thumb,
                    "views": int(v.get("statistics", {}).get("viewCount", 0)),
                    "duration": length,
                    "at": snippet.get("publishedAt", ""),
                    "vertical": True,
                })
            entries.sort(key=lambda c: c["views"], reverse=True)
            results.extend(cap_per_creator(entries, PER_CREATOR)[:YOUTUBE_PER_GAME])
        except (urllib.error.URLError, KeyError, ValueError) as error:
            log(f"YouTube: {game['youtube']} failed: {describe(error)}")
    return results


# MARK: Main

def mix(groups):
    """Alternates sources and games so the feed doesn't show one game ten times in a row."""
    queues = [list(g) for g in groups if g]
    mixed = []
    while any(queues):
        for queue in queues:
            if queue:
                mixed.append(queue.pop(0))
    return mixed


def main():
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=WINDOW_HOURS)
    try:
        twitch = twitch_clips(since)
    except (urllib.error.URLError, KeyError, ValueError) as error:
        log(f"Twitch failed: {describe(error)}")
        twitch = None
    try:
        youtube = youtube_clips(since)
    except (urllib.error.URLError, KeyError, ValueError) as error:
        log(f"YouTube failed: {describe(error)}")
        youtube = None

    previous = []
    if os.path.exists(OUTPUT):
        with open(OUTPUT) as f:
            previous = json.load(f).get("clips", [])
    # If a source failed this run, keep its clips from last time instead of dropping them.
    if twitch is None:
        twitch = [c for c in previous if c.get("source") == "twitch"]
    if youtube is None:
        youtube = [c for c in previous if c.get("source") == "youtube"]

    # Takedowns: clip ids or "creator:<name>" listed in blocklist.txt never reach the app.
    blocked_ids, blocked_creators = set(), set()
    blocklist = os.path.join(os.path.dirname(OUTPUT), "blocklist.txt")
    if os.path.exists(blocklist):
        with open(blocklist) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.lower().startswith("creator:"):
                    blocked_creators.add(line[8:].strip().lower())
                else:
                    blocked_ids.add(line)

    def allowed(clip):
        return clip["id"] not in blocked_ids and clip.get("creator", "").lower() not in blocked_creators

    twitch = [c for c in twitch if allowed(c)]
    youtube = [c for c in youtube if allowed(c)]

    groups = []
    for game in GAMES:
        groups.append([c for c in twitch if c["forum"] == game["forum"]])
        groups.append([c for c in youtube if c["forum"] == game["forum"]])
    clips = mix(groups)

    with open(OUTPUT, "w") as f:
        json.dump({"updated": iso(dt.datetime.now(dt.timezone.utc)), "clips": clips}, f, indent=1)
        f.write("\n")
    log(f"Wrote {len(clips)} clips ({len(twitch)} Twitch, {len(youtube)} YouTube)")


if __name__ == "__main__":
    main()
