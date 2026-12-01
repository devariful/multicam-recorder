# Multicam Recorder

Native Windows desktop app (Tkinter, no browser/Electron) for recording from several
USB-C 4K webcams at once, straight to local files. Up to 4 camera tiles, each with its
own resolution, aspect/crop, and microphone choice, a live preview, and its own
one-click Record/Stop — start and stop any camera independently, or all at once.

## Requirements

- Python 3.9+ (already installed on this machine)
- `ffmpeg` on PATH, built with DirectShow (`dshow`) support — already installed here
  (gyan.dev full build). Check with `ffmpeg -version`.
- Each camera ideally on its own USB-C controller/port, not a shared hub, when running
  3-4 cameras at 4K at once — USB bandwidth, not this app, is the limiting factor.

## Run

Double-click the **Multicam Recorder** shortcut on the Desktop — a real standalone
`.exe` (`dist/MulticamRecorder.exe`, built with PyInstaller), its own icon, no Python
console, nothing to set up. `app.py` itself can't be double-clicked usefully from
Explorer (no `.py` file association exists on this machine), which is why this exists.

Rebuilding the `.exe` after changing the code (one command, needs `pip install
pyinstaller` once):

```
pyinstaller --onefile --windowed --name "MulticamRecorder" --icon icon.ico app.py
```

`ffmpeg` is still found via PATH at runtime same as always — bundling the app doesn't
bundle `ffmpeg` itself, so it must stay installed/on PATH on whatever machine runs it.

To run from source instead (e.g. while developing): `python app.py` from this folder,
or double-click `Multicam Recorder.bat` (runs `pythonw app.py`, no console window).

## Usage

1. Plug in your cameras, then click **Refresh devices** if the app was already open.
2. On each camera tile: pick the camera, a resolution (every one the camera actually
   reports — pick a lower one like 720p/1080p instead of 4K to save disk space when you
   don't need full quality), a microphone (or `(no audio)`), and a Format — **Standard**
   (the camera's native 16:9), **Shorts** (9:16 vertical crop, centered) or **Square**
   (1:1 crop, centered). The live preview updates immediately to show the crop.
3. Set **Save to** (top bar) to the folder recordings get written into.
4. Click **● Record** on any tile to start just that camera — independently, the moment
   you click it. Every enabled camera runs its own `ffmpeg` process in parallel, so all
   4 can record at once. **■ Stop** on a tile ends only that one. **Start All** (top bar)
   shows a 3-2-1 countdown on every configured tile, then starts them all back-to-back
   so they begin as close together as independent processes can — useful for keeping
   multi-camera footage aligned. **Stop All** ends everything immediately, no countdown.
5. Files land as `camN_<timestamp>.mp4` (or `.mov` — see below) directly in the folder
   as they record (not buffered in RAM).

## Resolution choices and frame rate (including 60fps)

Every resolution a camera's driver actually reports is offered — not just the top one —
so you can trade quality for file size (4K vs 1080p vs 720p...).

60fps **is** available where the camera supports it (e.g. 1280x720 @ 59.94fps, listed
plainly with no suffix) — getting there took real investigation. A pin that advertises
"up to 60fps" as a *range* looked unreachable at first: ffmpeg's DirectShow input
rejected every value tried — the rounded decimal ffmpeg itself prints ("59.9999"), and
a plain "60" — both failing with `Could not set video options`. The actual fix: the
driver only accepts the *exact* NTSC-style fraction (true `60000/1001` = 59.94
repeating), which many UVC webcams use internally even when marketed as a round "60fps".
Requesting that precise value opens correctly and genuinely sustains close to 60fps —
confirmed on real hardware via `ffprobe` (185 frames in 3.09s). The app detects this
automatically and lists the snapped rate as a normal selectable option.

A label ending in **"(auto)"** is the *other*, safer case: the pin's own built-in
default rate (shown), kept alongside the higher one because the higher rate's real
throughput can still be bandwidth-capped at a large resolution (confirmed: a clean
~60fps at 720p vs only ~50fps at 1080p on the same camera, same request) — the "(auto)"
option is the guaranteed-reliable fallback if the higher one struggles on your setup.
A resolution with neither suffix nor an "(auto)" twin is a true fixed-rate pin and
records at exactly the rate shown.

## How it works

`devices.py` asks `ffmpeg -list_devices true -f dshow` for the camera/mic names Windows
exposes, and `-list_options true` per camera for its resolutions/rates. `recorder.py`
starts one `ffmpeg -f dshow ...` process per recording camera with the chosen
resolution/codec/mic/crop.

If the format is already compressed (mjpeg/h264 — the normal case for a real 4K UVC
webcam) AND no crop is applied, the file is a **straight stream copy**, no re-encoding:
re-encoding 4K through libx264 while also deriving a live preview was dropping frames
under load, while a copy keeps CPU load near zero so several simultaneous 4K cameras
stay reliable. Stream-copied mjpeg is saved as `.mov` (the standard container for it);
anything actually re-encoded (raw pixel formats, or ANY crop — Shorts/Square always
need a real decode+filter+encode pass) is `.mp4`. Stream-copy mjpeg files are large —
expect roughly 30 MB/s per 4K/30fps camera, so budget disk space and write bandwidth
(an SSD, not HDD) for several cameras at once; a lower resolution or a crop both avoid
this by re-encoding (much smaller files, more CPU per camera).

The live preview (shown both idle and while recording, including the crop) is NOT piped
over the process's stdout — that was tried first and it backpressures the whole ffmpeg
process if Python doesn't drain it instantly, which caused dropped frames. Instead each
camera's ffmpeg process continuously overwrites a small JPEG snapshot file
(`-update 1 -f image2`, scaled down, ~15fps) that the GUI just polls and redraws —
cheap, and it can never stall the actual recording output.

Stopping a recording never blocks the window: the actual stop (ask ffmpeg to finalize,
then terminate/kill if it doesn't) runs on a background thread while the tile shows
"Stopping…", and every ffmpeg process this app starts is also registered in a
process-tracking list (`frames.py`) with an `atexit` hook that force-kills anything
still alive when the app exits normally — a safety net against ever again losing track
of a running recording. (It does NOT help if the app is force-killed from Task Manager
instead of closed normally — `atexit` only runs on a normal exit.)

No cloud upload, no browser engine anywhere in this — everything is local processes and
local files.

## Exclusive device access

Most UVC webcams allow only **one** capture connection at a time. If the Windows
Camera app, Teams, Zoom, OBS, a browser tab, or another instance of this app already
has a camera open, ffmpeg will fail with `Could not run graph (sometimes caused by a
device already in use by other application)`. Close whatever else might be using that
camera before recording. This is also why this app only ever runs one ffmpeg process
per camera at a time (idle preview, or recording-with-preview) — never two.

## Not built yet (ask if you want these)

- A single shared "start all" countdown/sync marker burned into each file
