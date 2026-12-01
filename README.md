# Multicam Recorder

Native Windows desktop app (Tkinter, no browser/Electron) for recording from several
USB-C 4K webcams at once, straight to local MP4 files. Up to 4 camera slots, each with
its own resolution and microphone choice.

## Requirements

- Python 3.9+ (already installed on this machine)
- `ffmpeg` on PATH, built with DirectShow (`dshow`) support — already installed here
  (gyan.dev full build). Check with `ffmpeg -version`.
- Each camera ideally on its own USB-C controller/port, not a shared hub, when running
  3-4 cameras at 4K at once — USB bandwidth, not this app, is the limiting factor.

## Run

```
python app.py
```

## Usage

1. Plug in your cameras, then click **Refresh devices** if the app was already open.
2. For each camera you want to record: tick **Cam N**, pick the camera from the first
   dropdown, pick a resolution (auto-filled with what that camera reports), and pick a
   microphone (or leave `(no audio)`).
3. Set **Save to** to the folder you want the files written into.
4. **Start Recording** launches one `ffmpeg` process per enabled camera, writing
   `camN_<timestamp>.mp4` (or `.mov` — see below) directly to that folder as it
   records (not buffered in RAM). Each slot keeps showing its live preview while
   recording.
5. **Stop Recording** asks each `ffmpeg` process to finalize its file cleanly.

## How it works

`devices.py` asks `ffmpeg -list_devices true -f dshow` for the camera/mic names Windows
exposes, and `-list_options true` per camera for its *fixed-rate* resolutions (ranged-fps
pins like raw nv12 are skipped — ffmpeg's dshow input can't reliably lock an exact decimal
fps inside a range). `recorder.py` starts one `ffmpeg -f dshow ...` process per enabled
camera with the chosen resolution/codec and mic.

If the chosen format is already compressed (mjpeg/h264 — the normal case for a real 4K
UVC webcam), the file is a **straight stream copy**, no re-encoding: re-encoding 4K through
libx264 while also deriving a live preview was dropping frames under load, while a copy
keeps CPU load near zero so several simultaneous 4K cameras stay reliable. Stream-copied
mjpeg is saved as `.mov` (the standard container for it); anything actually re-encoded
(raw pixel formats only) is `.mp4`. The trade-off: mjpeg files are large — expect roughly
30 MB/s per 4K/30fps camera, so budget disk space and write bandwidth (an SSD, not HDD)
accordingly for 3-4 cameras at once.

The live preview (shown both idle and while recording) is NOT piped over the process's
stdout — that was tried first and it backpressures the whole ffmpeg process if Python
doesn't drain it instantly, which is what caused the dropped-frame problem above. Instead
each camera's ffmpeg process continuously overwrites a small JPEG snapshot file
(`-update 1 -f image2`, scaled down, ~6fps) that the GUI just polls and redraws — cheap,
and it can never stall the actual recording output.

No cloud upload, no browser engine anywhere in this — everything is local processes and
local files.

## Exclusive device access

Most UVC webcams allow only **one** capture connection at a time. If the Windows
Camera app, Teams, Zoom, OBS, a browser tab, or another instance of this app already
has a camera open, ffmpeg will fail with `Could not run graph (sometimes caused by a
device already in use by other application)`. Close whatever else might be using that
camera before recording. This is also why this app only ever runs one ffmpeg process
per camera at a time (idle preview, or recording-with-preview) — never two.

## Known limitation / needs testing with real hardware

The device-list and resolution-list parsing in `devices.py` was written against
ffmpeg's documented `dshow` output format, but this machine had no camera attached while
building it, so the exact text ffmpeg prints for your specific webcams hasn't been
verified. If **Refresh devices** shows no cameras or the resolution list looks wrong,
run this by hand and send the output:

```
ffmpeg -hide_banner -list_devices true -f dshow -i dummy
ffmpeg -hide_banner -list_options true -f dshow -i video="<exact camera name from above>"
```

## Not built yet (ask if you want these)

- A single shared "start all" countdown/sync marker burned into each file
