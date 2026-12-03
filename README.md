# pingd-clips

Clip list for the **Reels** tab in the Pingd app (repo `Youondeveteam/you-on`).

- `curate.py` asks the official **Twitch** and **YouTube** APIs for popular recent clips of each Pingd forum game (GTA VI, Rocket League, Battlefield 6, Modern Warfare 4, Fortnite) and writes `clips.json`.
- `.github/workflows/curate.yml` runs it **every 2 hours** on GitHub's scheduler and commits the new `clips.json`. Run it any time from **Actions › Curate clips › Run workflow**.
- GitHub Pages publishes this repo at `https://youondeveteam.github.io/pingd-clips/`. The app reads `clips.json` from there.
- `embed/twitch.html` and `embed/youtube.html` play a clip in that site's official embedded player. Nothing is downloaded or re-hosted: views and credit stay with the creator, and every clip in the app links back to the original.

## Setup (one time)

1. **Settings › Secrets and variables › Actions › New repository secret**, three times:
   - `TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET`, from an application at dev.twitch.tv › Your Console › Applications.
   - `YOUTUBE_API_KEY`, from Google Cloud Console with "YouTube Data API v3" turned on.
2. **Settings › Pages**: Source "Deploy from a branch", branch `main`, folder `/ (root)`.
3. **Actions › Curate clips › Run workflow** for the first run.

A source with no keys is skipped; if a source fails, its clips from the last run are kept.

## Filters

English only, last 72 hours, up to 3 minutes long, at most 2 clips per creator per game. Twitch channels labeled Sexual Themes, Drugs/Intoxication or Gambling are skipped; YouTube uses Safe Search (strict), embeddable videos only, and skips age-restricted videos. Settings are at the top of `curate.py`.

## Removing a clip

Add its `id` to `blocklist.txt` (one per line) and run the workflow. To stop a creator entirely, add `creator:<name>`.
