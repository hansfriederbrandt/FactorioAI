# Lights Out: stream runbook

*One AI, no humans: it plays Factorio alone, live, until it launches a rocket.* A "lights-out factory" is a factory
that runs fully automated, with the lights off because nobody is inside.

## Pieces

| Piece | What it does | Port |
|---|---|---|
| `arena monitor` | Overlay (`/overlay`) and full-screen cards (`/screen?mode=...`) for OBS | 8730 |
| `stream/relay.py` | OBS streams once to it; ffmpeg copies the stream to Twitch and YouTube | 1935 |
| `stream/watchdog.py` | Copilot review every 20 minutes, monitor approvals and self-upgrade flow | 8740 (localhost) |
| `stream/obs_setup.py` | Builds the OBS scenes over WebSocket; `--switch NAME` changes the scene | - |

Secrets live in `secrets/` (git-ignored): `stream.json` holds the OBS password and stream keys. The optional phone API
creates `phone_token` only when enabled.

## Show day

1. Start OBS (its WebSocket server is on) and Factorio (spectating, `/cam on`).
2. Start the bot's run (`arena local-run ...` or Resume on the monitor).
3. `powershell -ExecutionPolicy Bypass -File stream\start.ps1` starts the watchdog in the background (no window; log in `runs\watch\watchdog.log`). It runs the monitor, relay, bot run and game client itself while the stream is live, and closes them when it ends. The watchdog API listens on localhost only. `stream\stop.ps1` stops all the tooling.
4. In OBS: scene **Starting Soon**, then **Start Streaming**, then **Live** when ready.

Check the relay before going live: `uv run --no-sync python stream/relay.py --check` shows where it sends (keys masked).

## Scenes

| Scene | When |
|---|---|
| Starting Soon | Before going live (10-minute countdown; edit `t=` in the browser source URL) |
| Live | The game with the overlay |
| Self-Upgrading | Switched to automatically while Copilot fixes the bot |
| Fixing Bugs | Manual: something broke on our side |
| Between Runs | Manual, or automatic for 90 s while a resumed game loads |
| BRB / Ending | Manual |

## Copilot review and monitor approvals

Every 20 minutes by default, Copilot reads a review packet of the run (`runs/watch/reviews/`) and answers ok, unsure, problems or stuck.
The watchdog uses `mai-code-2-flash` by default. Use `--model` explicitly only to override it.
Reviews are scheduled only while a run is active. When the run stops or finishes, the schedule pauses and the monitor
shows no next review; it resumes on the next active run.

Start the watchdog independently of OBS or streaming:
`uv run --no-sync python stream/watchdog.py`

- **ok:** nothing happens.
- **unsure:** Copilot looks again after 20 minutes.
- **problems, or stuck and certain:** a detailed report appears in the monitor's **Upgrades** tab.

Use the monitor page on the same PC (`http://127.0.0.1:8730`) to respond:

- **Review now:** runs the normal review immediately on the newest run, even if a review report is open. The next
  interval starts when it finishes; an upgrade or approval in progress must finish first. The tab shows the countdown,
  configured model, and the last review's SDK-reported AI credits and model. The next review's cost is not known in advance.
  Review and fix sessions reuse one SDK conversation, and exact SDK-reported input/output/reasoning token fields,
  cache usage, duration, credits, and available cost fields are displayed on the Upgrades tab.
- **Let it run:** the alert closes and the bot carries on.
- **Fix this problem (+ instructions):** each finding has its own description and button. Selecting one immediately
  marks every other finding in that review "Not selected" and removes its button. An active bot saves and stops
  before the fix; an already stopped run can be fixed without a save, but must start fresh afterward. Copilot
  gets only the selected finding's plan, plus read/search tools and narrowly scoped edit and test tools (no shell,
  Git, secrets, game/server or run-folder access). It can edit only `bots/`, `tests/` and `docs/`, must pass a
  targeted test run, and the watchdog commits the change on the current branch. If the required
  change exceeds the approved plan, Copilot's uncommitted changes are discarded and the monitor asks for approval.
  Its `read_file` tool can read 1-based inclusive line ranges (up to 500 lines and 50,000 characters at a time),
  so it can inspect sections beyond the beginning of long files without expanding its access.
- **Continue from save / Restart on a new map:** shown after a successful fix; continuing requires a complete save.
  This is the human's approval to
  resume. Watchdog commits stay local; publish submodule commits before the parent commit when sharing them.

### Optional phone API

The old token-authenticated API remains available for phone/remote stream controls, but it is off the network by
default. Start the watchdog with `--phone-api` to bind it to `0.0.0.0`; only do this on a trusted network and add the
appropriate firewall rule. It is not needed for watchdog approvals.

**Starting over:** `uv run --no-sync python stream/watchdog.py --reset-next` makes the next stream start reset the
counters (Run #1, 0 upgrades) and begin a new game on a new map; `--cancel-reset` undoes it. Without it, a start
carries on the game from its last save.

**After every restart** (a resume, a fresh run, the game starting with the stream) the watchdog checks within 6 minutes
that the bot plays, the game server is up and, on air, that the client watches, OBS is on Live and the overlay follows
the run. All fine: a line in the log. Anything missing: an alert in the monitor.

Useful commands:

```
python .\start_watchdog.py --watchdog-check-minutes 20 # start the periodic watchdog separately
python .\stop_watchdog.py                               # stop the watchdog without stopping the bot
uv run --no-sync python stream/watchdog.py --token       # token for the optional phone API
uv run --no-sync python stream/watchdog.py --phone-api   # expose it on the network (trusted network only)
uv run --no-sync python stream/watchdog.py --packet      # what the next review sees
uv run --no-sync python stream/watchdog.py --packet --full-run  # full-game review packet, no Copilot call
uv run --no-sync python stream/watchdog.py --check-now   # one review now, no alert
```

## YouTube (horizontal + vertical)

In YouTube Studio create **two** streams, each with its own stream key. One is the normal 16:9 stream. The other is
for phones: YouTube puts a 9:16 stream in the Shorts feed, where new channels get found. Put both keys in
`secrets/stream.json`:

```json
{ "youtube_key": "xxxx-xxxx-xxxx-xxxx-xxxx", "youtube_vertical_key": "yyyy-yyyy-yyyy-yyyy-yyyy" }
```

The relay sends the main stream as it comes from OBS (8000 kbps) and builds the vertical stream with NVENC
(6000 kbps): the whole frame with the overlay on top, and the middle of the game zoomed in underneath. That's about
14 Mbps of your 29 Mbps upload. Add `"twitch_key"` later and Twitch gets the same stream as YouTube.

## Thumbnail

`stream/thumbnail.html` puts the bot's real text floor plan ("the AI reads this") next to the game ("and builds
this"). Render it to `media/stream-thumbnail.png`:

```
"C:\Program Files\Google\Chrome\Application\chrome.exe" --headless=new --hide-scrollbars --window-size=1280,720 --virtual-time-budget=6000 --screenshot=..\media\stream-thumbnail.png "file:///D:/Projekti/Tesserac/AI_Factorio/freeplay/stream/thumbnail.html"
```

Swap `stream/thumb-bg.jpg` for a screenshot of the current base (`?bg=other.jpg` also works) when the base looks better.

## Stream title and description

- **Title:** `AI Attempts to Beat Factorio | No Human Help, Day 1`
- **Description:** in `stream/description.txt`.
