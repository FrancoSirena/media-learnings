# Streamnico Music — how it works and how it is built

A private, self-hosted "Spotify" for the household: the music library lives in Jellyfin, the app adds
profiles, recommendations, album requests, mixes, podcasts and casting on top. Phone-first web app
(installable to the iPhone home screen), plus an Android Auto client (`code/android-auto`).

- URL: `http://<server>:8091` (container `music`, `python:3.12-slim`, stdlib only, no pip packages)
- Code: `code/music-app/` — mounted into the container at `/app`
- Data: `~/streamnico/music-app-data/` — mounted at `/data`
- Media: host `/mnt/media` — mounted read-write at `/media` (Jellyfin and Lidarr see it as `/data`)

## 1. Files

| File | What it is |
|---|---|
| `server.py` | HTTP server (`ThreadingHTTPServer`), the JSON API, library index, taste/Discover, album requests (Lidarr + Soulseek), Spotify import, likes/dislikes, delete/restore, casting bridge |
| `smartmix.py` | "Add more like this" for playlists and "Suggest more mixes"; owns its own SQLite file |
| `podcasts.py` | Library › Podcasts: search, follow, auto-download, progress, suggestions |
| `static/index.html` | app shell |
| `static/app.js` | the whole single-page app (vanilla JS, hash routes `#/…`) |
| `static/app.css` | styles (dark, phone-first) |

Outside this folder but part of the feature:

| File | What it is |
|---|---|
| `code/cast/caster.py` | Google Cast speakers; keeps the queue on the server so it plays while the phone sleeps |
| `code/ops/playlists/*.py` | nightly (03:45) generated playlists → Jellyfin and this app; keeps songs you add |
| `code/android-auto/` | Android Auto client (Media3) using the same API |

## 2. Data files (`/data`)

| File | Content |
|---|---|
| `state.json` | everything per profile under `users.<id>`: `name`, `ratings` (artist thumbs), `albums` (album thumbs), `songs` ("not for me"), `playlists`, `spotify` (Dec 13 snapshot, first profile only), `spotify_req`; shared: `wants` (album requests, each with `by`), `trash`, `cast_user` |
| `plays.jsonl` | one line per play: song id, time, seconds, `why` (source), `u` (profile; no `u` = the first profile) |
| `discover.json`, `discover-<id>.json` | Discover result per profile (recomputed every 6 h or after 25 plays) |
| `spotify-<id>.json` + `spotify-<id>-streams.json.gz` | imported Spotify history: summary + rows (time, artist, track, album, ms, skipped only) |
| `smartmix.db` | SQLite: playlist-refresh and suggested-mix runs and mixes (see §6) |
| `podcasts/` | podcast state (JSON); audio goes to `/media/podcasts/<show>/` |

Deleted music goes to `/media/.music-trash/<id>/…` (same disk, so it is a rename) for 30 days.

## 3. Profiles

- Picker on first open, no passwords. The choice is a cookie `mu`; `?u=` or the header `X-Music-User`
  also work. No or unknown profile = the first profile (`DEFAULT_USER`), so old clients, the Android
  Auto app and the playlist cron keep working.
- Shared: the song library, album requests (tagged with who asked), the trash.
- Per profile: thumbs, playlists, plays, Spotify data, Discover, mixes, podcast follows and progress.
- Plays from a speaker (`why` = `cast-…`) count for `state.cast_user`, the profile that started casting.

## 4. Library and taste

- `build_library()` reads every audio item from Jellyfin (one request, cached 5 min) into songs
  (`id, t, a, ak, al, alk, g, y, added, d, jfp …`) and albums. `ak`/`alk` are normalised keys.
  `added` is Jellyfin's `DateCreated` and is what "new music" means everywhere.
- `taste(uid)`: artist scores from this profile's plays (45-day half-life, skips count against),
  its Spotify history (1-year half-life on listening time, fading after the last stream) and thumbs:
  artist +8 / −100, album +3 / −2, liked songs +1.5 each (max +6 per artist), "not for me" songs
  −1 each (max −4).
- `compute_discover(uid)`: seeds from the top artists (padded with the library's biggest artists for a
  new profile), Deezer related artists and albums, and a `radio` map of similar artists you own
  (used by artist radios and smartmix).
- "Not for me" songs, albums and artists are dimmed in lists and never picked by radios, genre mixes,
  shuffle-all, Top played, Discover, or smartmix.

## 5. Album requests ("Get album")

`POST /api/want` adds a request; a background loop (`wants_loop`, every 60 s) moves it along:

1. Find or add the artist in Lidarr (monitor none, no discography).
2. Match the album (exact first; DeepSeek as a tie-breaker for close names), monitor it, search.
3. Torrent found → Lidarr downloads it via qBittorrent (behind the VPN) and imports it.
4. No torrent, or stuck for 3 h → Soulseek (slskd): search, pick a complete folder, download,
   Lidarr manual import. Up to 3 sources.
5. Album Lidarr does not list → straight from Soulseek into the music folder.
6. Done when the album is in Jellyfin. Statuses: `new → adding_artist → searching → downloading → done`,
   or `not_found` / `check` (needs a look). Downloads pause while someone watches a film.

Library › Requests: filters Pending / Needs a look / Done / All, waiting time per request, and
Cancel (`POST /api/want/cancel`): unmonitors the Lidarr album, removes its torrent from Lidarr's
queue and qBittorrent, cancels its Soulseek transfers, sweeps once more 2 minutes later. Files
already in the library are never touched.

## 6. Playlists, mixes and smartmix

- Playlists are per profile (`state.json`). "Liked songs" is the ♡ list.
- Home › Your mixes: artist radios (`#/radio/<artist>`: the artist plus similar artists you own, a
  fresh draw per "New mix") and genre mixes (`#/genre/<genre>`). Tapping opens the mix; Play plays it.
- `smartmix.py` keeps a light SQLite database, `smartmix.db`:
  - `runs(id, uid, kind, target, ts, since, until, scanned, added, ids, note, undone)` — one row per
    run. `until` is the newest `added` in the library at run time; the next run of the same kind and
    target only looks at songs added after it, so the library is not re-scanned each time.
  - `mixes(id, uid, name, sub, seed, created, updated, ids, run, hidden)`.
- **Add more like this** (playlist page, `POST /api/playlist/refresh`): scores the new songs by artist
  already in the playlist (+3), similar artist (+2), genre share (+2; genre alone only if ≥ 60 %),
  adds the best 25 at most (3 per artist) at the end. Never removes. The first refresh of a playlist
  looks at the whole library once. Undo (`/api/playlist/undo`) removes them, reopens the window and
  never offers those songs to that playlist again. Renaming a playlist keeps its history.
- **Suggest more mixes** (Home, `POST /api/mixes/suggest`): groups songs added since the last run —
  an artist with 4+ new songs → "<Artist> & similar"; a genre with 6+ new songs from 2+ artists →
  "New in <Genre>"; otherwise "Fresh finds". 40 songs each (2 new : 1 older by the same or similar
  artists), at most 4 per run; the same artist/genre again grows its existing mix. First run: last
  7 days or the newest 100 songs. Mix page `#/mix/<id>`.

## 7. Spotify history import

No OAuth (a personal Spotify developer app allows only the owner plus 5 hand-added users, needs
Premium and an https callback). Instead a guided page (`#/spotify`) walks through Spotify's privacy
page to request "Extended streaming history", then the zip (or JSON files) is uploaded
(`POST /api/spotify/import`, raw body, max 400 MB). Both the extended and the 1-year "Account data"
formats are parsed; podcasts, video and `__MACOSX` are skipped; uploads merge (same stream within
±1 minute counts once). Only time, artist, track, album, ms played and skipped are kept.

## 8. Likes, dislikes, delete

- Thumbs on artists (⋯ menu), albums (album page), songs ("Not for me"; ♡ = Liked songs), the × on
  Discover cards, thumbs-down on Now Playing (also skips).
- Delete from library (song, album, artist): files move to the trash folder, the matching Lidarr
  album is unmonitored (matched by file path, not title) so it is not downloaded again, Jellyfin
  rescans. Library › Recently deleted restores for 30 days; after that it is purged.

## 9. Podcasts (`podcasts.py`)

Nothing is suggested or downloaded for a profile until it searches a show and listens to it.
Listening 2+ minutes (or Follow) follows the show; followed shows keep their 5 newest unfinished
episodes (serial shows: the next 5) downloaded; finished episodes are deleted after 7 days.
Suggestions come from Apple Podcasts charts in the genres/language of followed shows. Podcast
listening never touches music plays, thumbs or Discover. Uses Apple's public iTunes endpoints.

## 10. API (all JSON; the profile comes from the `mu` cookie)

GET: `/api/library` (gzip), `/api/state`, `/api/home`, `/api/discover`, `/api/artist`, `/api/dzalbum`,
`/api/search`, `/api/users`, `/api/spotify`, `/api/cast/devices`, `/api/cast/status`, `/api/podcasts…`

POST: `/api/users`, `/api/play`, `/api/rate`, `/api/rate/album`, `/api/rate/song`, `/api/playlist`
(create/add/remove/reorder/delete/rename), `/api/playlist/refresh`, `/api/playlist/undo`,
`/api/mixes/suggest`, `/api/mixes/hide`, `/api/want`, `/api/want/cancel`, `/api/want/remove`,
`/api/delete`, `/api/restore`, `/api/spotify/import`, `/api/spotify/requested`, `/api/spotify/remove`,
`/api/cast/queue`, `/api/cast/cmd`, `/api/podcasts/…` (search, show, items, follow, progress, dismiss)

## 11. Outside services

Jellyfin (library, streams, images; one account), Lidarr (API key from its `config.xml`), slskd
(Soulseek, inside the VPN namespace), Deezer public API (related artists, album info), DeepSeek
(album-name tie-breaks), Apple iTunes Search/RSS (podcasts), the cast service. Secrets are read from
environment variables and files under `/secrets`, never from the code.
