# AI Cardio — Private AI Fitness Coach

AI Cardio is a free, private, real-time cardio coach that runs entirely in your browser. It uses your webcam and on-device pose detection (MediaPipe Tasks Vision) to count reps, time holds, and give form feedback — **no account, no sign-up, and no paid APIs**. Your workout video is processed locally in the tab and **never leaves your device**.

## Features

- **5 exercises, counted live**
  - Jumping Jacks (reps)
  - Plank Hold (seconds)
  - Spot Running (reps)
  - Spot Jumping (reps)
  - Jump Rope (reps)
- Real-time rep counting and form feedback from pose landmarks, with an optional skeleton / joint-angle overlay.
- Set a per-exercise goal (reps or seconds) — your choice of exercise and goal are remembered in `localStorage`.
- Voice coaching and sound cues (Web Speech / Web Audio), fully controllable in Settings.
- Lifetime and daily stats: totals, best session, streaks, and recent sessions, stored locally in IndexedDB (via Dexie).
- **JSON backup:** export all sessions, stats, and settings to `ai-cardio-backup.json`, and import that file later to restore (e.g. on a new browser/device). Import replaces current local data.
- Reset everything back to defaults from the stats section (with confirmation).

## Privacy

- No account, no analytics, no tracking, no server of our own.
- Camera frames are analysed on your device with MediaPipe. The video itself is never uploaded, recorded, or sent anywhere.
- Sessions, stats, and settings are stored only in your browser (IndexedDB + `localStorage`). Clearing site data deletes them — export a JSON backup if you want to keep them.
- **One unavoidable network dependency:** the MediaPipe WASM runtime and pose model are loaded from a CDN (jsDelivr / Google APIs) the first time you start a workout. That loads code/model files only — your video frames are not sent there. Everything else works offline once loaded, and no fonts or other external assets are fetched (system font stack).

## Tech stack

- Vite 8 + React 19 + TypeScript 7
- Tailwind CSS 3.4 (PostCSS + Autoprefixer) — v3 so the existing `@tailwind` directives and `@apply` design system work as written
- `@mediapipe/tasks-vision` for pose detection
- Dexie (IndexedDB) for local storage
- `lucide-react` icons

Cross-origin isolation headers (`Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Embedder-Policy: require-corp`) are set for the dev/preview servers to enable MediaPipe WASM threading where supported. Note: with `require-corp`, subresources must be CORS-enabled — the MediaPipe CDN assets are; if you self-host models you must serve them with suitable CORS headers.

## Run, build, preview

```bash
npm install
npm run dev      # start the dev server (camera needs a secure context — see below)
npm run build    # type-check (tsc -b) + production build to dist/
npm run preview  # preview the production build locally
```

Camera access (`getUserMedia`) requires a **secure context**: `http://localhost` counts as secure, as does HTTPS. Opening the app over plain HTTP on a LAN IP will generally block the camera. Use `npm run dev` on localhost, or serve the production build over HTTPS.

## Camera framing tips

Good framing makes counting dramatically more accurate:

- **Distance:** stand far enough back that your whole body (head to toe for jumping/running exercises) fits in frame with a little margin. At least roughly 2 arms'-lengths from the camera.
- **Eye level:** put the camera at about chest-to-head height, slightly tilted if needed — not on the floor looking up, not high above looking down.
- **Lighting:** face a light source; avoid backlight (bright window behind you) which silhouettes you and hides landmarks.
- **Background:** a plain, uncluttered background behind you helps. Avoid other people moving in frame — the detector may follow the wrong person.
- **Clothing:** fitted clothing contrasts better than very loose/baggy outfits against the background.
- **Plank:** side-on to the camera works best — your full profile head-to-toe should be visible, phone propped at floor level sideways.
- If counts feel off, step back, centre yourself, and re-check that hands/feet aren't leaving frame at the top/bottom of the movement.

## JSON backup

In the Home view stats section:

- **Export** downloads `ai-cardio-backup.json` containing your sessions, lifetime/daily stats, and settings (versioned).
- **Import** reads such a file and replaces the current local database with it, then refreshes the dashboard. Import your own exports only — a malformed file will be rejected by the JSON parser.

## Troubleshooting

- **Camera won't start / permission denied:** allow camera permission when prompted, close other apps/tabs using the camera, and make sure you're on `localhost` or HTTPS (secure context). Try reloading after granting permission.
- **"Secure context" / `getUserMedia` undefined errors:** you're not on localhost/HTTPS. See the secure-context note above.
- **Pose model fails to load:** check your network connection — the MediaPipe WASM/model are fetched from a CDN on first workout. Reload the page and retry; check the browser console for the failed request.
- **Counts are missed or doubled:** adjust framing per the tips above (further back, better light, full body in frame). Keep movements distinct and controlled rather than tiny.
- **No voice coaching:** voice uses the browser's built-in speech synthesis. Check Settings → voice enabled/volume, and that your browser/OS has a voice for the selected language. Chrome generally has the best support.
- **Stats disappeared:** data lives in this browser profile's IndexedDB. Clearing site data, using a different browser/profile, or a private-incognito window starts fresh. Restore from a JSON backup if you exported one.
- **Slow / janky detection:** close other tabs, plug in for laptop battery-saver limits, and lower other camera-heavy apps. Detection runs on-device CPU/GPU via WASM.

## Project layout

```
index.html                  App entry, dark background to avoid a white flash
vite.config.ts              React plugin, COOP/COEP headers, worker + chunk config
tailwind.config.js          Tailwind 3 theme (fitness/dark colors, fonts, animations)
postcss.config.js           Tailwind + Autoprefixer
src/
  types/                    Shared types and exercise configs
  vision/                   MediaPipe pose engine + smoothing
  exercises/                Per-exercise rep detectors
  audio/                    Voice coach + sound cues
  storage/                  Dexie/IndexedDB persistence, export/import/reset
  hooks/                    Camera, pose, settings, and stats hooks
  components/               WorkoutStage, ExerciseSelector, StatsDashboard, SettingsPanel
  pages/                    HomePage / WorkoutPage screens used by App
  App.tsx                   App shell: header, Home/Workout toggle, wiring
  main.tsx                  React root
  index.css                 Tailwind + design-system component classes
```
