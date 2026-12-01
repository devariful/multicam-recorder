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
    # stdin MUST be redirected explicitly: a windowed/console-less process (the
    # packaged .exe, built with --windowed) has no valid inherited stdin handle,
    # and Windows can hang or fail spawning the child without this - confirmed
    # live (refresh hung, and a preview restart after changing aspect silently
    # failed the same way inside previewer.py's own Popen call).
    proc = subprocess.run(
        [FFMPEG, "-hide_banner", *args],
        stdin=subprocess.DEVNULL,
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
    """Returns a sorted list of dicts: width, height, fps, fixed_fps, kind, codec.

    `kind` is "vcodec" for a compressed format (mjpeg, h264 — passed to ffmpeg as
    `-vcodec`) or "pixel_format" for a raw one (nv12, yuyv422, rgb24... — passed as
    `-pixel_format`); ffmpeg's dshow input needs the right flag for either to agree
    with -video_size/-framerate, or it reports "Could not set video options".

    Only distinct (width, height) == min == max entries are kept — that is how UVC
    webcams report their discrete supported resolutions.

    `fixed_fps` distinguishes two real cases, both verified live against a real
    camera (Lyra-CAM_28SX): a FIXED pin (min_fps == max_fps, e.g. mjpeg 4K@30) can
    be locked to that exact rate by passing -framerate — set `fixed_fps: True` and
    `fps` is that rate. A RANGED pin (e.g. nv12 reporting "fps=30 ... fps=59.9999",
    which LOOKS like "up to 60fps" support) can NOT actually be locked to any
    specific rate through ffmpeg's dshow input: every value tried (the max,
    "60", with or without -video_size/-pixel_format) failed with "Could not set
    video options" — but the resolution itself opens FINE as long as -framerate
    is simply omitted, which negotiates the pin's own default (confirmed = its
    reported min_fps every time tested). So ranged pins are kept too (earlier
    code discarded them entirely, wrongly throwing away otherwise-perfectly-usable
    720p/1080p options just because their advertised top fps wasn't reachable) —
    `fixed_fps: False` and `fps` is that min (the honest, actually-achieved rate);
    the caller (recorder.py/previewer.py) must omit -framerate for these.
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
        if min_w != max_w or min_h != max_h:
            continue
        fixed = min_fps == max_fps
        w, h = int(min_w), int(min_h)
        fps = float(max_fps) if fixed else float(min_fps)
        key = (w, h, fps, fixed)
        prev = seen.get(key)
        # Prefer a compressed codec (mjpeg/h264) over a raw one at the same
        # width/height/fps — cheaper to record (stream copy, no re-encode).
        if prev is None or (prev["kind"] != "vcodec" and kind == "vcodec"):
            seen[key] = {
                "width": w, "height": h, "fps": fps, "fixed_fps": fixed,
                "kind": kind, "codec": codec,
            }
    # A resolution that already has a FIXED pin at some fps doesn't need its
    # ranged (same-default-fps) twin cluttering the list.
    formats = list(seen.values())
    fixed_keys = {(f["width"], f["height"], f["fps"]) for f in formats if f["fixed_fps"]}
    formats = [
        f for f in formats
        if f["fixed_fps"] or (f["width"], f["height"], f["fps"]) not in fixed_keys
    ]
    return sorted(formats, key=lambda f: (-f["width"] * f["height"], -f["fps"]))


def format_label(fmt):
    base = f'{fmt["width"]}x{fmt["height"]} @ {fmt["fps"]:g}fps'
    return base if fmt.get("fixed_fps", True) else f"{base} (auto)"
