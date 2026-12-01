"""Live-preview plumbing shared by previewer.py (idle) and recorder.py (recording).

Preview frames travel through a small JPEG file that ffmpeg continuously
overwrites (image2 muxer, -update 1), polled from the Tk main loop. An earlier
version piped raw frames over the process's stdout pipe instead; that stalled
the WHOLE ffmpeg process (dshow input buffer overflowed, frames dropped from
the recorded file) whenever the Python side didn't drain the pipe promptly —
a plain buffered file write doesn't carry that risk.
"""
import atexit
import io

from PIL import Image

# Every ffmpeg process this app spawns (recording or preview) is registered
# here. A 2026-12-02 bug lost track of a recording's own process reference
# while the real ffmpeg kept running and writing a 16GB file nobody could stop
# through the UI anymore. This registry is independent of that per-row
# bookkeeping: whatever else goes wrong, nothing tracked here survives the
# Python process exiting.
_tracked_processes = []


def track_process(proc):
    _tracked_processes.append(proc)
    return proc


def _cleanup_tracked():
    for proc in _tracked_processes:
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass


atexit.register(_cleanup_tracked)


def preview_dimensions(src_width, src_height, target_width=360):
    height = round(target_width * src_height / src_width)
    height -= height % 2  # keep it even; safest for video filters
    return target_width, max(height, 2)


# aspect name -> (width, height) ratio. "standard" means no crop at all.
CROP_ASPECTS = {"standard": None, "shorts": (9, 16), "square": (1, 1)}


def crop_geometry(src_width, src_height, aspect):
    """Returns (out_w, out_h, ffmpeg_crop_filter) for a centered crop to
    `aspect` ("shorts" = 9:16 vertical, "square" = 1:1), or None for "standard"
    (no crop at all — the original stream passes through untouched)."""
    ratio = CROP_ASPECTS.get(aspect)
    if ratio is None:
        return None
    rw, rh = ratio
    out_w = src_width
    out_h = round(out_w * rh / rw)
    if out_h > src_height:
        out_h = src_height
        out_w = round(out_h * rw / rh)
    out_w -= out_w % 2
    out_h -= out_h % 2
    out_w, out_h = max(out_w, 2), max(out_h, 2)
    filter_str = f"crop={out_w}:{out_h}:(iw-{out_w})/2:(ih-{out_h})/2"
    return out_w, out_h, filter_str


class SnapshotFeed:
    def __init__(self, path, width, height):
        self.path = path
        self.width = width
        self.height = height
        self._last_mtime = None

    def latest_image(self):
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            return None
        if mtime == self._last_mtime:
            return None
        try:
            data = self.path.read_bytes()
        except OSError:
            return None
        try:
            image = Image.open(io.BytesIO(data))
            image.load()
        except Exception:
            # ffmpeg may be mid-write to this same filename; try again next tick.
            return None
        self._last_mtime = mtime
        return image.convert("RGB")
