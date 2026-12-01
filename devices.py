"""DirectShow device + capability enumeration via ffmpeg (no extra deps)."""
import re
import subprocess

FFMPEG = "ffmpeg"

# dshow prints two sections: "DirectShow video devices" and "DirectShow audio devices".
# Each device is a quoted name on its own line; everything else (alternative name,
# pin name, etc.) is indented further and ignored here.
# Two formats seen in the wild: newer ffmpeg builds put the kind on the name line
# itself ("Device Name" (video)); older ones only print section headers and leave
# bare quoted names under them. Handle both.
_DEVICE_LINE_TYPED = re.compile(r'^"(.+)"\s*\((video|audio)\)\s*$')
_DEVICE_LINE_BARE = re.compile(r'^"(.+)"\s*$')
_SECTION_VIDEO = re.compile(r"DirectShow video devices")
_SECTION_AUDIO = re.compile(r"DirectShow audio devices")
_ALT_NAME_LINE = re.compile(r"Alternative name")


def _run(args):
    proc = subprocess.run(
        [FFMPEG, "-hide_banner", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=15,
    )
    return proc.stderr


def list_devices():
    """Returns (video_devices, audio_devices) as lists of device names."""
    output = _run(["-list_devices", "true", "-f", "dshow", "-i", "dummy"])
    video, audio = [], []
    section = None
    for line in output.splitlines():
        if _SECTION_VIDEO.search(line):
            section = "video"
            continue
        if _SECTION_AUDIO.search(line):
            section = "audio"
            continue
        if _ALT_NAME_LINE.search(line):
            continue
        # ffmpeg prefixes lines with a log tag like "[dshow @ 0x...] " or
        # "[in#0 @ 0x...] " depending on build/version; strip whichever appears.
        stripped = re.sub(r"^\[[^\]]+\]\s*", "", line).strip()
        typed = _DEVICE_LINE_TYPED.match(stripped)
        if typed:
            (video if typed.group(2) == "video" else audio).append(typed.group(1))
            continue
        bare = _DEVICE_LINE_BARE.match(stripped)
        if bare and section == "video":
            video.append(bare.group(1))
        elif bare and section == "audio":
            audio.append(bare.group(1))
    return video, audio


# One line per offered pin format, e.g.:
#   vcodec=mjpeg  min s=640x480 fps=5 max s=3840x2160 fps=30
#   pixel_format=yuyv422  min s=640x480 fps=5 max s=1280x720 fps=30
_OPTION_LINE = re.compile(
    r"(vcodec|pixel_format)=(\S+)\s+min s=(\d+)x(\d+) fps=([\d.]+) "
    r"max s=(\d+)x(\d+) fps=([\d.]+)"
)


def list_video_formats(device_name):
    """Returns a sorted list of dicts: width, height, fps, kind, codec.

    `kind` is "vcodec" for a compressed format (mjpeg, h264 — passed to ffmpeg as
    `-vcodec`) or "pixel_format" for a raw one (nv12, yuyv422, rgb24... — passed as
    `-pixel_format`); ffmpeg's dshow input needs the right flag for either to agree
    with -video_size/-framerate, or it reports "Could not set video options".

    Only distinct (width, height) == min == max entries are kept — that is how UVC
    webcams report their discrete supported resolutions. min_fps == max_fps is
    required too: a RANGED pin (e.g. nv12 reporting "fps=30 ... fps=59.9999", which
    looks like "up to 60fps" support) cannot actually be locked to a specific rate
    through ffmpeg's dshow input — every value tried (59.9999, 60, with or without
    -video_size) failed with "Could not set video options" on a real such camera;
    only the pin's own fixed default (usually 30) opens at all. So a camera only
    offers a frame-rate CHOICE here when it has two or more separate FIXED pins at
    the same resolution (e.g. true discrete 30fps and 60fps pins) — every such
    fixed combination is kept, not just the fastest, so the UI can list them all.
    """
    output = _run(
        ["-list_options", "true", "-f", "dshow", "-i", f"video={device_name}"]
    )
    seen = {}
    for line in output.splitlines():
        m = _OPTION_LINE.search(line)
        if not m:
            continue
        kind, codec, min_w, min_h, min_fps, max_w, max_h, max_fps = m.groups()
        if min_w != max_w or min_h != max_h or min_fps != max_fps:
            continue
        w, h, fps = int(min_w), int(min_h), float(max_fps)
        key = (w, h, fps)
        prev = seen.get(key)
        # Prefer a compressed codec (mjpeg/h264) over a raw one at the same
        # width/height/fps — cheaper to record (stream copy, no re-encode).
        if prev is None or (prev["kind"] != "vcodec" and kind == "vcodec"):
            seen[key] = {"width": w, "height": h, "fps": fps, "kind": kind, "codec": codec}
    return sorted(seen.values(), key=lambda f: (-f["width"] * f["height"], -f["fps"]))


def format_label(fmt):
    return f'{fmt["width"]}x{fmt["height"]} @ {fmt["fps"]:g}fps'
