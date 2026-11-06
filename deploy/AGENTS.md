# deploy

The addon runs on the Mac mini `winnie` (user `nolan`) from `~/apps/stremio_fork`, on port 7070, because the macOS AirPlay Receiver holds 7000.

- `com.ngormley.stremio-addon.plist`: a user LaunchAgent. It starts the server at login, restarts it if it exits, and runs it under `caffeinate -is` so that winnie does not sleep. The log is `~/Library/Logs/stremio-addon.log`.
- Install or reload it on winnie:
  `cp deploy/com.ngormley.stremio-addon.plist ~/Library/LaunchAgents/ && launchctl bootout gui/$(id -u)/com.ngormley.stremio-addon; launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ngormley.stremio-addon.plist`
- Update the code: push from the laptop (`git push winnie graph-engine`), then on winnie run `git pull`, `npm ci --omit=dev`, `uv sync --no-dev` (in `engine/`), and `launchctl kickstart -k gui/$(id -u)/com.ngormley.stremio-addon`.
- Data that is not in git: `.env` (PORT=7070, BACKUP_DIR), `.cache/` (ratings.json is the source of truth on winnie), and `engine/data/engine.duckdb`, which is built on the laptop (ingest, graph, TMDB keywords, recommendations and text, MovieLens, vibes) and copied with scp whenever its tables change.
- winnie is at 192.168.1.162 since the internet provider change of 2026-11 (before: 10.0.0.229, reserved on the old router). Addon URL: `http://192.168.1.162:7070/manifest.json`. A Stremio install that still uses an old address shows stale cached rows; remove the addon and install the new URL from a computer.
- `picks-lab-worker.md`: the prompt of the scheduled Claude worker that runs in the Claude app on winnie, works in `~/dev/stremio_fork`, and deploys here. Recreate the scheduled task from this file if it is lost.
- `~/Library/LaunchAgents/com.ngormley.claude-app.plist` on winnie keeps the Claude app open, so the scheduled worker can run.
- Stremio clients install `http://<winnie LAN IP>:7070/manifest.json` from a computer. The account sync gives it to the TVs, even though Stremio refuses plain-HTTP addons when they are installed on the TV itself.
- Does The Dog Die: `DDD_API_KEY` in `.env` turns on the daily backfill (`lib/ddd.js`, 70 titles a day into `.cache/ddd/`) and the /check lookups. The `content_warnings` table is derived from TMDB keywords and `.cache/ddd/`, so after a database copy from the laptop run `uv run engine warnings` in `engine/` on winnie (the next backfill also rebuilds it).
