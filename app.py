"""Multi-camera 4K recorder: one-click independent recording per camera, a live
preview per slot, resolution/mic pickers, straight to local files via ffmpeg +
DirectShow. No browser, no cloud upload."""
import datetime
import json
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageOps, ImageTk

import devices
from previewer import PreviewFeed
from recorder import CameraRecording

MAX_CAMERAS = 4
NONE_MIC = "(no audio)"
START_ALL_COUNTDOWN = 3
SETTINGS_PATH = Path.home() / ".multicam-recorder" / "settings.json"

# -- dark, professional palette -------------------------------------------
BG_APP = "#0f1013"
BG_HEADER = "#14161b"
BG_CARD = "#1a1c23"
BG_CARD_RECORDING = "#241619"
BORDER_IDLE = "#2a2d36"
BORDER_RECORDING = "#e5484d"
BORDER_LIVE = "#2ecc71"
TEXT_PRIMARY = "#f2f2f5"
TEXT_MUTED = "#8b8d98"
ACCENT = "#e5484d"
ACCENT_HOVER = "#ff5a5f"
GREEN = "#2ecc71"
FONT_FAMILY = "Segoe UI"
PLACEHOLDER_COLOR = (18, 19, 23)
# The on-screen preview box is a FIXED size regardless of the camera's chosen
# aspect/crop (Standard/Shorts/Square) — the image is letterboxed/pillarboxed
# to fit. Without this, picking Shorts (9:16) made the live preview frame
# itself tall (e.g. 360x640px), which grew the whole tile and pushed its
# resolution/mic/aspect dropdowns and Record button off the bottom of the
# window - reported live, visually confirmed via screenshot.
PREVIEW_BOX_WIDTH = 360
PREVIEW_BOX_HEIGHT = 240

ASPECT_LABELS = {
    "standard": "Standard (16:9)",
    "shorts": "Shorts (9:16)",
    "square": "Square (1:1)",
}
ASPECT_BY_LABEL = {v: k for k, v in ASPECT_LABELS.items()}


class CameraRow:
    def __init__(self, parent, index, video_devices, audio_devices, callbacks):
        self.index = index
        self.video_devices = video_devices
        self.audio_devices = audio_devices
        self.formats = []
        self.recording = None
        self.preview_feed = None
        self._on_device_change = callbacks["on_device_change"]
        self._on_record_toggle = callbacks["on_record_toggle"]

        self.camera_var = tk.StringVar()
        self.resolution_var = tk.StringVar()
        self.mic_var = tk.StringVar(value=NONE_MIC)
        self.aspect_var = tk.StringVar(value=ASPECT_LABELS["standard"])

        self.card = tk.Frame(
            parent, bg=BG_CARD, highlightthickness=2,
            highlightbackground=BORDER_IDLE, highlightcolor=BORDER_IDLE,
        )
        self.card.grid(
            row=index // 2, column=index % 2, sticky="nsew", padx=8, pady=8
        )

        preview_wrap = tk.Frame(self.card, bg="black")
        preview_wrap.pack(fill="x", padx=10, pady=(10, 0))
        self.preview_label = tk.Label(preview_wrap, bg="black", bd=0)
        self.preview_label.pack()
        self._placeholder_photo = None
        self.set_placeholder(PREVIEW_BOX_WIDTH, PREVIEW_BOX_HEIGHT)

        self.badge_topleft = tk.Label(
            self.card, text=f"CAM {index + 1}", font=(FONT_FAMILY, 9, "bold"),
            bg="#000000", fg=TEXT_PRIMARY, padx=7, pady=2,
        )
        self.badge_topleft.place(in_=self.preview_label, x=8, y=8, anchor="nw")

        self.badge_topright = tk.Label(
            self.card, text="NO CAMERA", font=(FONT_FAMILY, 9, "bold"),
            bg="#000000", fg=TEXT_MUTED, padx=7, pady=2,
        )
        self.badge_topright.place(in_=self.preview_label, relx=1.0, x=-8, y=8, anchor="ne")

        self.countdown_label = tk.Label(
            self.card, font=(FONT_FAMILY, 56, "bold"), bg="#000000", fg="white",
        )

        settings = tk.Frame(self.card, bg=BG_CARD)
        settings.pack(fill="x", padx=10, pady=(10, 6))
        settings.columnconfigure((0, 1, 2), weight=1)

        self.camera_box = self._combobox(settings, self.camera_var, video_devices)
        self.camera_box.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.camera_box.bind("<<ComboboxSelected>>", self._on_camera_change)

        self.resolution_box = self._combobox(settings, self.resolution_var, [])
        self.resolution_box.grid(row=0, column=1, sticky="ew", padx=4)
        self.resolution_box.bind("<<ComboboxSelected>>", self._on_resolution_change)

        self.mic_box = self._combobox(
            settings, self.mic_var, [NONE_MIC] + audio_devices
        )
        self.mic_box.grid(row=0, column=2, sticky="ew", padx=(4, 0))

        self.aspect_box = self._combobox(
            settings, self.aspect_var, list(ASPECT_LABELS.values())
        )
        self.aspect_box.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        self.aspect_box.bind("<<ComboboxSelected>>", self._on_aspect_change)

        self.record_btn = tk.Button(
            self.card, text="●  Record", font=(FONT_FAMILY, 11, "bold"),
            bg=BG_CARD, fg=ACCENT, activebackground=BORDER_IDLE, activeforeground=ACCENT_HOVER,
            relief="flat", bd=0, pady=10, cursor="hand2",
            highlightthickness=1, highlightbackground=ACCENT, highlightcolor=ACCENT,
            command=lambda: self._on_record_toggle(self),
        )
        self.record_btn.pack(fill="x", padx=10, pady=(0, 10))

    @staticmethod
    def _combobox(parent, var, values):
        return ttk.Combobox(
            parent, textvariable=var, values=values, state="readonly",
            width=10, style="Dark.TCombobox",
        )

    def set_placeholder(self, width, height):
        self._placeholder_photo = ImageTk.PhotoImage(
            Image.new("RGB", (width, height), PLACEHOLDER_COLOR)
        )
        self.preview_label.configure(image=self._placeholder_photo)

    def _on_camera_change(self, _event=None):
        name = self.camera_var.get()
        if not name:
            return
        self.formats = devices.list_video_formats(name)
        labels = [devices.format_label(f) for f in self.formats]
        self.resolution_box["values"] = labels
        if labels:
            self.resolution_box.current(0)
        self.badge_topleft.configure(text=labels[0] if labels else "NO FORMAT")
        self._on_device_change(self)

    def _on_resolution_change(self, _event=None):
        idx = self.resolution_box.current()
        if 0 <= idx < len(self.formats):
            self.badge_topleft.configure(text=devices.format_label(self.formats[idx]))
        self._on_device_change(self)

    def _on_aspect_change(self, _event=None):
        self._on_device_change(self)

    def selected_format(self):
        idx = self.resolution_box.current()
        if idx < 0 or idx >= len(self.formats):
            return None
        return self.formats[idx]

    def selected_mic(self):
        mic = self.mic_var.get()
        return None if mic == NONE_MIC else mic

    def selected_aspect(self):
        return ASPECT_BY_LABEL.get(self.aspect_var.get(), "standard")

    def set_controls_enabled(self, is_enabled):
        state = "readonly" if is_enabled else "disabled"
        for widget in (self.camera_box, self.resolution_box, self.mic_box, self.aspect_box):
            widget.configure(state=state)

    def update_device_lists(self, video_devices, audio_devices):
        """Refreshes only the camera/mic dropdown OPTIONS (e.g. a newly plugged
        in camera now shows up to pick). Never touches the current selection,
        the live preview, or an active recording."""
        self.video_devices = video_devices
        self.audio_devices = audio_devices
        self.camera_box["values"] = video_devices
        self.mic_box["values"] = [NONE_MIC] + audio_devices

    def show_countdown(self, n):
        self.countdown_label.configure(text=str(n))
        self.countdown_label.place(in_=self.preview_label, relx=0, rely=0, relwidth=1, relheight=1)
        self.countdown_label.lift()

    def hide_countdown(self):
        self.countdown_label.place_forget()

    def active_frame_source(self):
        return self.recording if self.recording is not None else self.preview_feed

    def set_status_recording(self, elapsed_seconds=None):
        self.card.configure(
            highlightbackground=BORDER_RECORDING, highlightcolor=BORDER_RECORDING,
            bg=BG_CARD_RECORDING,
        )
        text = "REC" if elapsed_seconds is None else (
            f"REC {elapsed_seconds // 60:02d}:{elapsed_seconds % 60:02d}"
        )
        self.badge_topright.configure(text=f"●  {text}", bg=ACCENT, fg="white")
        self.record_btn.configure(
            text="■  Stop", bg=ACCENT, fg="white",
            activebackground=ACCENT_HOVER, highlightbackground=ACCENT,
        )

    def set_status_live(self):
        self.card.configure(highlightbackground=BORDER_LIVE, highlightcolor=BORDER_LIVE, bg=BG_CARD)
        self.badge_topright.configure(text="●  LIVE", bg="#15351f", fg=GREEN)
        self.record_btn.configure(
            text="●  Record", bg=BG_CARD, fg=ACCENT,
            activebackground=BORDER_IDLE, highlightbackground=ACCENT,
        )

    def set_status_idle(self):
        self.card.configure(highlightbackground=BORDER_IDLE, highlightcolor=BORDER_IDLE, bg=BG_CARD)
        self.badge_topright.configure(text="NO CAMERA", bg="#000000", fg=TEXT_MUTED)
        self.record_btn.configure(
            text="●  Record", bg=BG_CARD, fg=ACCENT,
            activebackground=BORDER_IDLE, highlightbackground=ACCENT,
        )

    def to_settings(self):
        return {
            "camera": self.camera_var.get(),
            "resolution": self.resolution_var.get(),
            "mic": self.mic_var.get(),
            "aspect": self.aspect_var.get(),
        }

    def apply_settings(self, saved):
        if not saved:
            return
        if saved.get("aspect") in ASPECT_BY_LABEL:
            self.aspect_var.set(saved["aspect"])
        if saved.get("camera") in self.video_devices:
            self.camera_var.set(saved["camera"])
            self._on_camera_change()
            if saved.get("resolution") in self.resolution_box["values"]:
                self.resolution_var.set(saved["resolution"])
                idx = list(self.resolution_box["values"]).index(saved["resolution"])
                if 0 <= idx < len(self.formats):
                    self.badge_topleft.configure(text=devices.format_label(self.formats[idx]))
        if saved.get("mic") in self.mic_box["values"]:
            self.mic_var.set(saved["mic"])


class App:
    def __init__(self, root):
        self.root = root
        root.title("Multicam Recorder")
        root.geometry("1360x840")
        root.minsize(900, 600)
        root.configure(bg=BG_APP)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._setup_style()

        self.video_devices = []
        self.audio_devices = []
        self.rows = []
        self.saved_settings = self._load_settings()

        header = tk.Frame(root, bg=BG_HEADER)
        header.pack(fill="x")
        inner = tk.Frame(header, bg=BG_HEADER)
        inner.pack(fill="x", padx=20, pady=14)

        brand = tk.Frame(inner, bg=BG_HEADER)
        brand.pack(side="left")
        tk.Label(
            brand, text="MULTICAM", font=(FONT_FAMILY, 16, "bold"),
            bg=BG_HEADER, fg=TEXT_PRIMARY,
        ).pack(side="left")
        tk.Label(
            brand, text=" RECORDER", font=(FONT_FAMILY, 16, "bold"),
            bg=BG_HEADER, fg=ACCENT,
        ).pack(side="left")

        controls = tk.Frame(inner, bg=BG_HEADER)
        controls.pack(side="right")

        tk.Label(
            controls, text="Save to", font=(FONT_FAMILY, 9), bg=BG_HEADER, fg=TEXT_MUTED,
        ).pack(side="left", padx=(0, 6))
        default_folder = self.saved_settings.get(
            "folder", str(Path.home() / "Videos" / "Multicam")
        )
        self.folder_var = tk.StringVar(value=default_folder)
        tk.Entry(
            controls, textvariable=self.folder_var, width=36,
            bg="#1f2128", fg=TEXT_PRIMARY, insertbackground=TEXT_PRIMARY,
            relief="flat", highlightthickness=1, highlightbackground=BORDER_IDLE,
        ).pack(side="left", padx=(0, 8), ipady=5)

        self._ghost_button(controls, "Browse…", self._browse_folder).pack(side="left", padx=4)
        self._ghost_button(controls, "Refresh devices", self._refresh_devices).pack(side="left", padx=4)
        self._ghost_button(controls, "Stop All", self.stop_all).pack(side="left", padx=(16, 4))
        self.start_all_btn = self._solid_button(controls, "●  Start All", self.start_all)
        self.start_all_btn.pack(side="left", padx=4)

        self.rows_frame = tk.Frame(root, bg=BG_APP)
        self.rows_frame.pack(fill="both", expand=True, padx=12, pady=12)
        self.rows_frame.columnconfigure(0, weight=1)
        self.rows_frame.columnconfigure(1, weight=1)
        self.rows_frame.rowconfigure(0, weight=1)
        self.rows_frame.rowconfigure(1, weight=1)

        self._refresh_devices()
        self._tick()

    def _setup_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "Dark.TCombobox",
            fieldbackground="#1f2128", background="#1f2128",
            foreground=TEXT_PRIMARY, arrowcolor=TEXT_MUTED,
            bordercolor=BORDER_IDLE, lightcolor="#1f2128", darkcolor="#1f2128",
            padding=6,
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", "#1f2128"), ("disabled", "#17181d")],
            foreground=[("disabled", TEXT_MUTED)],
        )
        self.root.option_add("*TCombobox*Listbox.background", "#1f2128")
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT_PRIMARY)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.font", f"{{{FONT_FAMILY}}} 10")

    def _ghost_button(self, parent, text, command):
        return tk.Button(
            parent, text=text, command=command, font=(FONT_FAMILY, 9),
            bg=BG_HEADER, fg=TEXT_MUTED, activebackground="#1f2128", activeforeground=TEXT_PRIMARY,
            relief="flat", bd=0, padx=10, pady=6, cursor="hand2",
            highlightthickness=1, highlightbackground=BORDER_IDLE,
        )

    def _solid_button(self, parent, text, command):
        return tk.Button(
            parent, text=text, command=command, font=(FONT_FAMILY, 9, "bold"),
            bg=ACCENT, fg="white", activebackground=ACCENT_HOVER, activeforeground="white",
            relief="flat", bd=0, padx=12, pady=6, cursor="hand2",
        )

    # -- settings persistence --------------------------------------------
    def _load_settings(self):
        try:
            return json.loads(SETTINGS_PATH.read_text())
        except (OSError, ValueError):
            return {}

    def _save_settings(self):
        data = {
            "folder": self.folder_var.get(),
            "rows": [row.to_settings() for row in self.rows],
        }
        try:
            SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
            SETTINGS_PATH.write_text(json.dumps(data, indent=2))
        except OSError:
            pass

    # -- device + preview handling ---------------------------------------
    def _browse_folder(self):
        chosen = filedialog.askdirectory(initialdir=self.folder_var.get())
        if chosen:
            self.folder_var.set(chosen)

    def _refresh_devices(self):
        self.video_devices, self.audio_devices = devices.list_devices()

        if not self.rows:
            # First-time build only: create every tile from scratch, restoring
            # last session's choices.
            saved_rows = self.saved_settings.get("rows", [])
            callbacks = {
                "on_device_change": self._on_row_device_change,
                "on_record_toggle": self._on_row_record_toggle,
            }
            self.rows = []
            for i in range(MAX_CAMERAS):
                row = CameraRow(
                    self.rows_frame, i, self.video_devices, self.audio_devices, callbacks
                )
                if i < len(saved_rows):
                    row.apply_settings(saved_rows[i])
                    self._start_preview(row)
                self.rows.append(row)
        else:
            # A later "Refresh devices" click: NEVER destroy/recreate tiles -
            # that would silently orphan any active recording (its process has
            # no row left to reference it, same class of bug as the 16GB leak)
            # and would also reset every other tile's current camera/resolution
            # /mic/aspect choice and live preview for no reason. Just update
            # the camera/mic dropdown OPTIONS on every tile so newly connected
            # devices show up to pick from; nothing already selected, running,
            # or recording is touched.
            for row in self.rows:
                row.update_device_lists(self.video_devices, self.audio_devices)

        if not self.video_devices:
            messagebox.showwarning(
                "No cameras found",
                "ffmpeg did not report any DirectShow video devices.\n"
                "Plug in the cameras and click Refresh devices.",
            )

    def _on_row_device_change(self, row):
        self._start_preview(row)

    def _start_preview(self, row):
        self._stop_preview(row)
        fmt = row.selected_format()
        if not row.camera_var.get() or fmt is None:
            row.set_status_idle()
            return
        try:
            row.preview_feed = PreviewFeed(
                row.camera_var.get(), fmt, row.index, aspect=row.selected_aspect()
            )
            row.set_status_live()
        except OSError:
            row.preview_feed = None
            row.set_status_idle()

    def _stop_preview(self, row):
        if row.preview_feed is not None:
            row.preview_feed.stop()
            row.preview_feed = None

    # -- recording ---------------------------------------------------------
    def _on_row_record_toggle(self, row):
        if row.recording is not None:
            self.stop_single(row)
        else:
            self.start_single(row)

    def start_single(self, row):
        if not row.camera_var.get() or row.selected_format() is None:
            messagebox.showinfo(
                "Pick a camera", f"Choose a camera and resolution for Cam {row.index + 1} first."
            )
            return
        if row.recording is not None:
            return

        out_dir = Path(self.folder_var.get())
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self._save_settings()

        self._stop_preview(row)  # free the device before the recorder opens it
        output_path = out_dir / f"cam{row.index + 1}_{stamp}.mp4"
        recording = CameraRecording(
            label=f"Cam {row.index + 1}",
            video_device=row.camera_var.get(),
            fmt=row.selected_format(),
            audio_device=row.selected_mic(),
            output_path=output_path,
            row_index=row.index,
            aspect=row.selected_aspect(),
        )
        recording.start()
        row.recording = recording
        row.set_controls_enabled(False)
        row.set_status_recording()

    def stop_single(self, row):
        if row.recording is None or row.recording.stopping:
            return
        row.record_btn.configure(state="disabled", text="■  Stopping…")
        row.recording.stop_async()

    def start_all(self):
        startable = [
            r for r in self.rows
            if r.recording is None and r.camera_var.get() and r.selected_format() is not None
        ]
        if not startable:
            messagebox.showinfo("Nothing to record", "Pick a camera and resolution on at least one card first.")
            return
        self.start_all_btn.configure(state="disabled")
        for row in startable:
            row.set_controls_enabled(False)
            row.record_btn.configure(state="disabled")
        self._countdown_tick(startable, START_ALL_COUNTDOWN)

    def _countdown_tick(self, rows, remaining):
        if remaining > 0:
            for row in rows:
                row.show_countdown(remaining)
            self.root.after(1000, lambda: self._countdown_tick(rows, remaining - 1))
            return
        for row in rows:
            row.hide_countdown()
        # Fire every camera's ffmpeg process back-to-back, no per-row delay, so
        # they start as close together in real time as independent processes can.
        for row in rows:
            self.start_single(row)
            row.record_btn.configure(state="normal")  # re-enable as the Stop button
        self.start_all_btn.configure(state="normal")

    def stop_all(self):
        for row in self.rows:
            if row.recording is not None:
                self.stop_single(row)

    # -- main loop -----------------------------------------------------
    def _tick(self):
        for row in self.rows:
            rec = row.recording
            if rec is not None:
                if rec.stopped:
                    row.recording = None
                    row.set_controls_enabled(True)
                    row.record_btn.configure(state="normal")
                    self._start_preview(row)
                elif rec.stopping:
                    pass  # keep showing "Stopping…"; worker thread will finish it
                elif rec.failed_early():
                    row.badge_topright.configure(text="●  ERROR", bg=ACCENT, fg="white")
                    row.recording = None
                    row.set_controls_enabled(True)
                    self._start_preview(row)
                elif rec.is_running():
                    row.set_status_recording(int(rec.elapsed()))
            self._render_frame(row)
        self.root.after(80, self._tick)

    def _render_frame(self, row):
        source = row.active_frame_source()
        if source is None:
            return
        image = source.latest_image()
        if image is None:
            return
        # Fit into the fixed preview box (pillarbox a vertical Shorts crop,
        # letterbox nothing for 16:9/1:1) rather than resizing the Label to the
        # image's own dimensions — the tile's layout must never depend on the
        # chosen aspect/crop.
        fitted = ImageOps.pad(
            image, (PREVIEW_BOX_WIDTH, PREVIEW_BOX_HEIGHT),
            color=PLACEHOLDER_COLOR, centering=(0.5, 0.5),
        )
        photo = ImageTk.PhotoImage(fitted)
        row.preview_label.configure(image=photo)
        row._last_photo = photo  # keep a reference or Tk drops the image

    def _on_close(self):
        self._save_settings()
        for row in self.rows:
            self._stop_preview(row)
            if row.recording:
                row.recording.stop()
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
