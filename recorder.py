"""Starts/stops one ffmpeg capture process per camera, writing straight to disk.

The same process also derives a scaled-down live-preview feed from the SAME
captured stream (an image2 snapshot file, not a pipe — see frames.py for why),
so the camera is only ever opened by one ffmpeg process at a time: a second
DirectShow graph on the same device usually fails or steals frames.

Whenever the camera's chosen format is already compressed (mjpeg/h264, the
common case for real UVC webcams), the recorded file is a straight stream
copy — no re-encode — because re-encoding 4K through libx264 was dropping
frames ("real-time buffer too full") under load; copy keeps CPU load near
zero so 3-4 simultaneous 4K cameras stay reliable. Raw pixel formats (nv12,
yuyv422...) still get encoded, since writing them uncompressed would be
impractically large."""
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from frames import SnapshotFeed, crop_geometry, preview_dimensions, track_process

FFMPEG = "ffmpeg"


class CameraRecording:
    def __init__(
        self, label, video_device, fmt, audio_device, output_path, row_index=0,
        aspect="standard",
    ):
        self.label = label
        self.process = None
        self.start_time = None
        self.error = None
        self._stderr_tail = []
        self._reader_thread = None
        self.stopping = False
        self.stopped = False

        crop = crop_geometry(fmt["width"], fmt["height"], aspect)
        preview_w, preview_h = preview_dimensions(
            crop[0] if crop else fmt["width"], crop[1] if crop else fmt["height"]
        )
        jpg_path = Path(tempfile.gettempdir()) / f"multicam_preview_cam{row_index}.jpg"
        self.snapshot = SnapshotFeed(jpg_path, preview_w, preview_h)

        # Cropping always needs a real decode+filter+encode pass, so there is no
        # stream-copy path once `aspect` != "standard" — the output is always a
        # fresh .mp4 (never mjpeg-in-.mov) in that case.
        if crop is None and fmt["kind"] == "vcodec" and fmt["codec"] == "mjpeg":
            # Stream-copying mjpeg into .mp4 triggers container warnings in some
            # players; .mov is the standard, well-supported container for it.
            output_path = output_path.with_suffix(".mov")
        else:
            output_path = output_path.with_suffix(".mp4")
        self.output_path = output_path
        self._cmd = self._build_command(
            video_device, fmt, audio_device, output_path,
            preview_w, preview_h, jpg_path, crop,
        )

    def _build_command(self, video_device, fmt, audio_device, output_path, pw, ph, jpg_path, crop):
        args = [
            FFMPEG, "-hide_banner", "-y",
            "-f", "dshow", "-rtbufsize", "200M",
            "-video_size", f'{fmt["width"]}x{fmt["height"]}',
        ]
        if fmt.get("fixed_fps", True):
            args += ["-framerate", f'{fmt["fps"]:g}']
        # else: a ranged pin — asking dshow for ANY explicit -framerate here
        # fails ("Could not set video options"); omitting it negotiates the
        # pin's own default instead, which is what fmt["fps"] already reports.
        if fmt["kind"] == "vcodec":
            args += ["-vcodec", fmt["codec"]]
        else:
            args += ["-pixel_format", fmt["codec"]]
        input_value = f"video={video_device}"
        if audio_device:
            input_value += f":audio={audio_device}"
        args += ["-i", input_value]

        if crop is None:
            args += [
                "-filter_complex", f"[0:v]scale={pw}:{ph},fps=15[prevout]",
                "-map", "0:v",
            ]
            if fmt["kind"] == "vcodec":
                args += ["-c:v", "copy"]
            else:
                args += [
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                    "-pix_fmt", "yuv420p",
                ]
        else:
            _, _, crop_filter = crop
            args += [
                "-filter_complex",
                f"[0:v]{crop_filter}[rec];"
                f"[rec]split=2[recout][prev];[prev]scale={pw}:{ph},fps=15[prevout]",
                "-map", "[recout]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                "-pix_fmt", "yuv420p",
            ]
        if audio_device:
            args += ["-map", "0:a", "-c:a", "aac", "-b:a", "192k"]
        args += [str(output_path)]

        args += [
            "-map", "[prevout]", "-update", "1", "-q:v", "4",
            "-f", "image2", str(jpg_path),
        ]
        return args

    def start(self):
        self.process = track_process(subprocess.Popen(
            self._cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ))
        self.start_time = time.monotonic()
        self._reader_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._reader_thread.start()

    def latest_image(self):
        return self.snapshot.latest_image()

    def _drain_stderr(self):
        for raw_line in self.process.stderr:
            self._stderr_tail.append(raw_line.decode(errors="replace").rstrip())
            self._stderr_tail = self._stderr_tail[-20:]

    def elapsed(self):
        if self.start_time is None:
            return 0.0
        return time.monotonic() - self.start_time

    def is_running(self):
        return self.process is not None and self.process.poll() is None

    def failed_early(self):
        """True if ffmpeg exited quickly without ever being stopped on purpose."""
        return (
            self.process is not None
            and self.process.poll() is not None
            and self.process.returncode != 0
            and self.elapsed() < 3.0
        )

    def last_error_lines(self):
        return "\n".join(self._stderr_tail[-5:])

    def stop(self, timeout=5.0):
        """Ask ffmpeg to finalize the file cleanly ('q' on stdin), then fall back.
        Blocking — only for the app-exit path, where waiting briefly is fine."""
        if not self.is_running():
            self.stopped = True
            return
        try:
            self.process.stdin.write(b"q")
            self.process.stdin.flush()
        except OSError:
            pass
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3.0)
        try:
            self.snapshot.path.unlink()
        except OSError:
            pass
        self.stopped = True

    def stop_async(self, timeout=5.0):
        """Non-blocking stop for the GUI thread — never freezes the window, and
        the row keeps its reference to THIS object (via `stopping`/`stopped`)
        until the real process is confirmed dead, so nothing can lose track of
        it the way a 2026-12-02 bug did (orphaned ffmpeg wrote 16GB unseen)."""
        if self.stopping or self.stopped:
            return
        if not self.is_running():
            self.stopped = True
            return
        self.stopping = True

        def worker():
            self.stop(timeout=timeout)
            self.stopping = False

        threading.Thread(target=worker, daemon=True).start()
