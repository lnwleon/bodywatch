# BODYWATCH — design rules

Re-read this file before every change. If a change breaks a rule, it does not ship.

Direction: a local personal-health instrument in the visual language of a sci-fi
biometric hub — deep navy, thin cyan instrument lines, one warm orange control accent.
The shell may look like a hub; every reading is still only what the watch measures.

## 1. Hierarchy
- Overview is the one hero screen: the 3D body with live heart rate. One hero per screen.
- Secondary: current heart rate, night resting HR, steps today. Tertiary: history charts.
- Only the hero and active controls get glow. Everything else is flat, dim and quiet.
- Records and Device are flat, dense, data-first modules. No hero glow, no chart theatre.

## 2. Shell and navigation
- Left rail: logo, then icon + 11px label modules — Overview, Records, Device. About sits at the bottom.
- Top bar: wordmark, module crumb, the active module's tabs, then state tag, sync time, Sync now.
- Tabs belong to the active module and must change something real:
  - Overview: All findings / Heart / Movement / Sleep — filters the findings feed.
  - Records: Days / Nights / Sources — switches the saved-data tables.
  - Device: Watch / Data quality / Not measurable — switches device facts and limits.
- Modules are deep-linkable (#overview, #records, #device; optional /tab). Tabs stay in the current module.
- The rail's ? button opens the sources dialog ("where these numbers come from").

## 3. Color meaning
- Deep navy foundation: bg `#050916`, navy glass panels, slate-blue hairline borders.
- cyan `#2fe0e0` — measured data only
- red `#e8484a` — heart, and alerts only
- amber `#e8b64a` — caution / stale / "worth a look" / "still learning"
- orange `#ff8a3d` — navigation and controls only (active rail item, active tab, Sync now).
  Never used on a health reading or a chart.
- neutral blue-greys — everything else. Body text contrast >= 4.5:1.
- Define all of them as CSS variables.

## 4. Type scale (px)
11 / 12 / 14 / 16 / 24 / 56. Nothing below 11.
Rajdhani for numbers, headings and labels. IBM Plex Sans for sentences.
Tabular numerals on every reading. Max 2 weights.

## 5. Spacing and radius
4px grid: 4, 8, 12, 16, 24, 32.
Radius 4px (small) and 12px (panels) only. Tiles and tables inside a panel take 4px.
Rhythm is uneven on purpose: tight inside groups, generous between groups.

## 6. Layout
- Desktop: rail (72px) + main. Overview keeps the two-column grid:
  body panel >= 55% of the window width, centered, with the leader line to the heart-rate card.
- Left column: heart-rate hero card, two compact cards, charts stacked; findings under the body.
- Records and Device use dense tile grids and tables, not the Overview grid.
- Below 1120px: rail becomes a top strip, Overview becomes one column, body stage min 480px.
- Records/Device scroll inside their view; Overview fits one window at 1348×718.

## 7. 3D body
Real anatomical mesh (body surface + skeleton + heart) from github.com/ashemag/human-atlas;
read only `app/anatomy.ts` and the scene setup file. Holographic: translucent fresnel/rim-light shader,
faint scanlines, slow sway around the front, glowing platform ring. Heart pulses at the real BPM.
- Skeleton: skull, ribs, spine, pelvis and limbs layered beneath the skin in a paler blue-white; it is
  reference anatomy, never a health reading, and the legend says "skeleton — BodyParts3D reference".
- Default framing is the torso/head crop (head to mid-thigh) so the skeleton reads; scrolling out
  reaches the full body and the platform ring. The fallback SVG stays full-body.
- One wrist callout (left wrist) shows only the real watch battery ("watch 88%"); it hides when
  there is no snapshot or the mesh is unavailable.
Licenses: app code MIT; BodyParts3D geometry CC BY 4.0 (attribution required, including the
derived skeleton pack).

## 8. Charts
No stray "0" baselines. Scale y to the data range.
- Pulse: line + min/max markers + last-point dot + hover tooltip.
- Steps: always 7 day slots, today highlighted, 7,000 reference line.
- Nightly resting HR: dots with a faint range band.
Every chart gets a designed empty state ("Collecting: 1 of 7 nights"), never a flat line.

## 9. Real data only
- Every number, tile and table row maps to a payload field. If the payload lacks it, show "—".
- Never show SpO2, temperature, blood pressure, HRV, ECG, stress, fitness scores, treatments,
  schedules or vehicle/device-grid filler. Capability limits come from `coach.not_possible`.
- Sleep is always labelled "estimated". Anything older than 30 minutes is dimmed and marked "stale".
- No diagnosis, no "normal/abnormal", no treatment advice. Use "within / outside your usual range".
- Footer: "Not a medical device."

## 10. Motion
One staggered panel reveal on load (~400ms), number tick-up, heartbeat pulse.
Switching modules or tabs swaps content immediately — no second staged reveal.
Respect `prefers-reduced-motion`. No other animation.

## 11. Copy
- No `127.0.0.1:8765` in the header; it belongs in a status tooltip.
- No fake ECG card; no gauge that has no sensor behind it.
- No medical-sounding claims ("Everything looks normal", "Illness watch"). Use neutral wording:
  "Synced · within your recent range".
- Empty states say what is missing and how it arrives.
- No filler microcopy, no emoji.

## 12. No generic tells
- Overview: no uniform card grid, no identical glows. Records/Device may be dense, but stay flat.
- No pill-shaped badges, no neon gradient orbs, no decorative status rings, no purple gradients.
- One signature cluster only: corner-bracket frames on the hero panels, plus the two thin
  leader callouts (heart → HR card, wrist → watch battery). No other lines, brackets or labels.
  Never add injury/condition markers, SpO2, temperature, "life %" or other invented telemetry
  like the UI references: there is no sensor behind them.

## How to work
Order for the reskin: (1) design rules + shell, (2) overview reskin, (3) real Records/Device modules,
(4) 3D + motion polish. After each step: output only changed files or diffs, then stop.
Do not install new packages or add features without asking.
If unsure about an API, say so instead of guessing.
