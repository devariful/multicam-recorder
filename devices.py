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

# A RANGED pin's advertised top rate (e.g. "fps=59.9999") looked unreachable at
# first — every value tried (that rounded decimal, a plain "60", with/without
# -video_size/-pixel_format) failed with "Could not set video options" on real
# hardware. The actual blocker: the driver only accepts an EXACT NTSC-style
# fractional frame interval (true 60000/1001 = 59.94 repeating), not ffmpeg's
# own rounded display of it and not a clean integer. Requesting "59.94" exactly
# opens correctly — confirmed live, genuine ~60fps throughput at 720p and
# ~50fps at 1080p (USB bandwidth caps it there, still well above the 30fps
# default). This list snaps a reported ranged-pin max to the nearest standard
# broadcast rate so that value can be offered as a real, selectable option.
_STANDARD_RATES = [23.976, 24.0, 25.0, 29.97, 30.0, 48.0, 50.0, 59.94, 60.0, 119.88, 120.0]
_NTSC_RATES = {23.976, 29.97, 59.94, 119.88}


def _snap_to_standard_rate(fps, tolerance=0.2):
    candidates = [r for r in _STANDARD_RATES if abs(r - fps) <= tolerance]
    if not candidates:
        return None
    # When both a clean integer (60.0) and its NTSC-fractional twin (59.94) are
    # in range, prefer the NTSC one: live testing on real hardware found the
    # clean "60" request fails ("Could not set video options") while the exact
    # fraction opens and genuinely sustains ~60fps — many UVC webcams are
    # internally NTSC-locked even when marketed as a round number.
    ntsc = [r for r in candidates if r in _NTSC_RATES]
    return ntsc[0] if ntsc else candidates[0]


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
    `fps` is that rate. A RANGED pin (e.g. nv12 reporting "fps=30 ... fps=59.9999")
    offers the pin's own safe default (`fixed_fps: False`, `fps` = the reported
    min) AND, when the reported max snaps close to a standard broadcast rate
    (see `_snap_to_standard_rate`), a SECOND entry at that exact snapped value
    (`fixed_fps: True`) — requesting that precise fraction (not the raw decimal,
    not a plain integer) is what actually unlocks it. Both are kept since the
    higher rate's real-world throughput can still be bandwidth-capped at a large
    resolution (confirmed: ~50fps at 1080p vs a clean ~60fps at 720p on the same
    camera) — the plain default stays available as a guaranteed-safe fallback.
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
        if not fixed:
            snapped = _snap_to_standard_rate(float(max_fps))
            if snapped is not None and snapped > fps:
                snap_key = (w, h, snapped, True)
                if snap_key not in seen:
                    seen[snap_key] = {
                        "width": w, "height": h, "fps": snapped, "fixed_fps": True,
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
