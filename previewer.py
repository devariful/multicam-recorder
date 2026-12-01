"""Idle live-preview capture: one small ffmpeg process per camera, used while a
row is not actively recording. Recording itself provides its own preview feed
(see recorder.py) so the camera is never opened by two processes at once."""
import subprocess
import tempfile
from pathlib import Path

from frames import SnapshotFeed, crop_geometry, preview_dimensions, track_process

FFMPEG = "ffmpeg"


class PreviewFeed:
    def __init__(self, video_device, fmt, row_index, aspect="standard"):
        crop = crop_geometry(fmt["width"], fmt["height"], aspect)
        width, height = preview_dimensions(
            crop[0] if crop else fmt["width"], crop[1] if crop else fmt["height"]
        )
        jpg_path = Path(tempfile.gettempdir()) / f"multicam_preview_cam{row_index}.jpg"
        args = [
            FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "dshow",
            "-video_size", f'{fmt["width"]}x{fmt["height"]}',
        ]
        if fmt.get("fixed_fps", True):
            args += ["-framerate", f'{fmt["fps"]:g}']
        if fmt["kind"] == "vcodec":
            args += ["-vcodec", fmt["codec"]]
        else:
            args += ["-pixel_format", fmt["codec"]]
        vf = f"{crop[2]}," if crop else ""
        args += [
            "-i", f"video={video_device}",
            "-vf", f"{vf}scale={width}:{height},fps=15",
            "-update", "1", "-q:v", "4", "-f", "image2", str(jpg_path),
        ]
        self.process = track_process(subprocess.Popen(
            args, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ))
        self.snapshot = SnapshotFeed(jpg_path, width, height)

    def latest_image(self):
        return self.snapshot.latest_image()

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
        try:
            self.snapshot.path.unlink()
        except OSError:
            pass
