# BodyWatch

**A local-first personal health instrument for the oraimo Watch 6R (OSW-823).**
Your watch talks straight to your computer over Bluetooth — no account, no cloud, no vendor app. Every reading stays in a SQLite file on your machine and becomes a live dashboard built around a 3D anatomical figure.

Built and designed by **Leon Njoroge** ([@lnwleon](https://github.com/lnwleon)).

![BodyWatch overview — 3D skeleton with heart-rate and watch-battery callouts](docs/overview.png)

<p align="center"><sub>Overview screen (illustrative demo data).</sub></p>

---

## What it does

- **Syncs directly over Bluetooth LE.** A small Python bridge reads heart rate, steps, distance, energy, sleep stages and battery from the watch on a 5-minute loop and stores each snapshot in `watch.db`. It speaks the watch's own BLE protocol and sends read-only queries — no settings writes, no firmware flashing.
- **Shows a live 3D body.** The Overview centres on a real anatomical figure built from BodyParts3D: translucent skin over the skeleton, and a heart that pulses at your measured BPM. Two thin leader lines carry real values only — heart → resting/current BPM card, left wrist → the watch battery from the last snapshot. Zoom out to see the full body and platform ring.
- **Turns snapshots into honest findings.** A deterministic analytics layer computes personal baselines and trends from what the watch actually measures: resting heart rate and its drift, daily steps against a reference band, day/night heart-rate shape, inferred sleep-window regularity, and wear coverage. No AI guesswork, no invented numbers.
- **Says what it cannot measure.** Blood oxygen, blood pressure, ECG/arrhythmia, VO2max, stress scores and diagnosis are listed as *Not measurable* rather than faked. Sleep is always labelled **estimated** (it is inferred from heart rate alone). Every insight carries a confidence label; weak signals say "still learning".
- **Keeps your data local.** The server binds `127.0.0.1` only. The UI loads its libraries from public CDNs, and nothing else leaves the machine. Your database and raw frame logs are git-ignored.

## A look inside

| Overview | Records |
|---|---|
| ![Overview](docs/overview.png) | ![Records](docs/records.png) |

<sub>Screenshots use illustrative demo data.</sub>

Three modules, deep-linkable and keyboard-friendly:

- **Overview** — heart-rate hero card, night resting HR, steps today, pulse/steps/night charts, findings feed with tabs (All / Heart / Movement / Sleep).
- **Records** — saved days, nights and sources straight from the database.
- **Device** — last snapshot, sync-loop facts, data-quality counters and the *Not measurable* limits.

## Architecture

```text
oraimo Watch 6R
      │  BLE (GATT notifications + read-only protocol queries)
      ▼
ble/watch.py · ble/log_watch.py ──▶ ble/data/watch.db   (SQLite, local only)
                                          │
                 ┌────────────────────────┼─────────────────────────┐
                 ▼                        ▼                         ▼
      analytics.py · sleep.py      health.py · narrator.py      payload.py
      rolling median + MAD,        findings, wording,          one JSON view
      CuSum shifts, gates          confidence labels           of everything
                                          │
                                          ▼
                             ble/server.py  (HTTP on 127.0.0.1:8765)
                                          │
                                          ▼
                             web/app.html — one self-contained page
                             Chart.js (charts) · three.js (3D body)
```

- **Collector** — `ble/log_watch.py` scans for oraimo Watch 6R, reads the watch's own history and battery, and writes one snapshot per cycle. `ble/watch.py` implements the read-only command client.
- **Analytics** — pure Python, deterministic, independently tested (`ble/analytics.py`, `ble/sleep.py`, `ble/health.py`).
- **Narrator** — a template engine that reads *only* findings, never raw readings, and every sentence must pass a validator: numbers must exist in the findings, no diagnosis or "normal/abnormal" wording, and a confidence label is required.
- **UI** — a single HTML file with a small design system (deep navy, measured-cyan, heart-red, caution-amber, control-orange), Rajdhani + IBM Plex Sans, and the 3D figure. `DESIGN.md` is the binding rulebook for every visual and copy decision.

## Project layout

```text
ble/
  app.py            desktop entry point (server + collector + app window)
  server.py         127.0.0.1-only HTTP server and sync loop
  watch.py          read-only watch protocol client
  log_watch.py      collector: BLE → SQLite
  payload.py        builds the single JSON payload the UI consumes
  analytics.py      baselines, CuSum, step range, circadian shape
  sleep.py          inferred sleep windows from heart rate
  health.py         findings assembly and wording
  narrator.py       safe template narrator + validator
  radio.py          Windows helper: turn the Bluetooth radio on
  collect.py        headless collector
  config.json       optional age / sex / step target
  check_hourly.py   diagnostic: hourly activity vs daily totals
  walk_test.py      diagnostic: two-phase step calibration
  scan_gatt.py      read-only GATT explorer
tests/              72 unit tests for analytics, sleep and narrator
tools/
  install.py        install to %LOCALAPPDATA%\BodyWatch + shortcuts
  build_skeleton.py rebuild the compact bone pack from BodyParts3D
  make_icon.py      regenerate the app icon
web/
  app.html          the whole UI (HTML/CSS/JS, no build step)
  models/           BodyParts3D skin, heart and skeleton packs
  icon.ico
docs/               README screenshots
DESIGN.md           design rules
```

## Getting started

**Requirements:** Windows 10/11, Python 3.10+ (tested on 3.14), a Bluetooth LE adapter, and an oraimo Watch 6R nearby with Bluetooth on and disconnected from your phone (the watch accepts one connection at a time). No vendor app or account is needed.

```powershell
git clone https://github.com/lnwleon/bodywatch.git
cd bodywatch

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

python ble\app.py
```

The first run creates `ble/data/watch.db`. The app opens a chrome-less Edge window on `http://127.0.0.1:8765/` and starts syncing; closing the window stops everything.

Useful options:

```powershell
python ble\app.py --headless            # server + collector, no window
python ble\app.py --port 8799           # fixed port
python ble\app.py --interval 300        # seconds between sync cycles
python ble\app.py --skip-first-sync     # open the UI without waiting for BLE
```

Optional: install it as a desktop app with Start Menu + Desktop shortcuts:

```powershell
python tools\install.py
```

Your settings (`ble/config.json`) and history survive a reinstall.

### Tests

```powershell
python -m unittest discover -s tests -v
```

72 tests pin the analytics and narrator rules against synthetic data: gates and "still learning" behaviour, the 28-night window, MAD spread, CuSum shifts, day/night counting, and the narrator's no-invented-numbers / no-diagnosis validation.

### Rebuilding the 3D bone layer (optional)

`web/models/skeleton.json` and `skeleton-0.bin` are already included. To rebuild them from the upstream BodyParts3D chunks:

```powershell
python tools\build_skeleton.py
```

The script downloads only the atlas chunks that hold skeletal parts (cached outside the project in `%LOCALAPPDATA%\BodyWatch\build-cache\atlas`) and merges the 296 skeletal meshes into one bone pack. Nothing is fetched at app runtime.

## Privacy and safety

- **Local by design.** Health data, device addresses and raw frame logs live only in `ble/data/watch.db` and `ble/log/frames.jsonl`. Both are git-ignored.
- **Read-only BLE.** The app only reads from the watch. It does not change settings, trigger measurements or flash firmware.
- **Honest by rule.** Only measured or clearly labelled derived values appear. There is no SpO2, temperature, blood pressure, HRV, ECG, stress score or "life %" anywhere, because this watch does not expose trustworthy measurements for them.
- **Not a medical device.** BodyWatch does not diagnose, treat or rule anything out. It shows patterns against your own usual range and suggests talking to a clinician if something persists or you have symptoms.

## Credits and licence

The application code and design are by **Leon Njoroge** and released under the [MIT License](LICENSE). The MIT licence covers the original BodyWatch code only; the third-party material below keeps its own terms and attribution:

- **Anatomy:** BodyParts3D 4.0, © The Database Center for Life Science, licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Axes/units converted, meshes simplified, skeleton merged into a compact bone pack. Full notice: [`web/models/ATTRIBUTION.md`](web/models/ATTRIBUTION.md). The 3D viewer approach follows [ashemag/human-atlas](https://github.com/ashemag/human-atlas) (MIT).
- **Libraries:** [Chart.js](https://www.chartjs.org/) (MIT) and [three.js](https://threejs.org/) (MIT), loaded from public CDNs.
- **Typeface:** Rajdhani (SIL Open Font License 1.1), loaded from a public CDN.

> BodyWatch is an independent personal project and is not affiliated with or endorsed by oraimo.
