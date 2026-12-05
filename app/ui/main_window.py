import os, sys, subprocess, threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

from ..config import (APP_NAME, BG, PANEL, PANEL2, TEXT, MUTED, ACCENT, DIM, QUALITY_PRESETS, DEFAULT_QUALITY,
                      SUBTITLE_FONTS, DEFAULT_SUB_SIZE)
from ..utils import find_tool, fmt, unique_folder
from ..ffmpeg_tools import probe, detect_gpu, JobControl
from ..splitter import make_parts
from ..timeline import make_sequence, MediaItem, move_item, layout_cues, parse_time, parse_speed, SPEEDS
from ..subtitles import parse_srt, cut_cues, adjust_cues, parse_rate, short_time, SYNC_PRESETS
from ..job import JobOptions, run_job, export_single_clip, edited_name, unique_path, same_file
from .styles import apply_styles
from ..design import Design
from .design_tab import DesignTab
from .widgets import px

CHECK_ON, CHECK_OFF = "☑", "☐"


def _dpi_aware():
    """Windows: draw at the real screen resolution (sharp text + preview) instead of being bitmap-stretched
    at 125% / 150% display scaling. Must run before the Tk window exists."""
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


class App(tk.Tk):
    def __init__(self):
        _dpi_aware()
        super().__init__()
        self.title(APP_NAME)
        self.geometry(f"{self.px(1240)}x{self.px(780)}")
        self.minsize(self.px(1050), self.px(640))
        if sys.platform.startswith("win"):
            self.after(0, lambda: self.state("zoomed"))      # start maximised: big preview, like a video editor
        self.configure(bg=BG)

        self.ffmpeg, self.ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
        self.video, self.duration, self.parts = "", 0.0, []   # duration = length of the EDITED video
        self.main_info = None
        self.media = []                             # timeline.MediaItem list in play order (one is the main film)
        self.clip_sel, self._clip_drag = None, None  # selected clip index in the Clips lane / drag state
        self.layout = None                          # timeline.Layout: trim / speed / join (parts use its time)
        self.selected = set()                       # indices of parts that will be cut
        self.out_root = str(Path.home() / "Videos" / "MovieCutterExports")
        self.last_folder = ""
        self.cues, self.sub_path = [], ""
        self.gpu = None
        self.design = Design()
        self.ctl, self.running = JobControl(), False

        self.minutes = tk.StringVar(value="5")
        self.mode = tk.StringVar(value="accurate")
        self.quality = tk.StringVar(value=DEFAULT_QUALITY)
        self.use_gpu = tk.BooleanVar(value=True)
        self.sub_mode = tk.StringVar(value="burn")
        self.sub_font = tk.StringVar(value=SUBTITLE_FONTS[0])
        self.sub_size = tk.IntVar(value=DEFAULT_SUB_SIZE)
        self.sub_delay = tk.StringVar(value="0.0")              # seconds, + = later
        self.sub_sync = tk.StringVar(value=next(iter(SYNC_PRESETS)))   # "1.000  (none)"
        self.range_var = tk.StringVar()
        self.trim_start, self.trim_end = tk.StringVar(), tk.StringVar()     # "1:30" / "90", empty = start / end
        self.speed = tk.StringVar(value="1.0x")
        self.minutes.trace_add("write", lambda *a: self.refresh_parts())

        apply_styles(self)
        self._build()
        for v in (self.sub_delay, self.sub_sync):
            v.trace_add("write", self._sub_timing_changed)
        for v in (self.trim_start, self.trim_end, self.speed):
            v.trace_add("write", self._edit_changed)
        self.rebuild_layout()
        if not self.ffmpeg or not self.ffprobe:
            self.after(300, self.warn_ffmpeg)
        else:
            threading.Thread(target=self._detect_gpu, daemon=True).start()

    # ================= layout =================
    def _build(self):
        top = ttk.Frame(self, style="Top.TFrame", padding=(22, 10)); top.pack(fill="x")
        ttk.Label(top, text="🎬  " + APP_NAME, style="Title.TLabel").pack(side="left")
        self.tab_cut = ttk.Button(top, text="✂  Cut", command=lambda: self.show_tab("cut"))
        self.tab_design = ttk.Button(top, text="🎨  Design", command=lambda: self.show_tab("design"))
        self.tab_cut.pack(side="left", padx=(28, 4)); self.tab_design.pack(side="left")
        self.badge = ttk.Label(top, text="", style="Badge.TLabel"); self.badge.pack(side="right")
        self._bottom()   # created before the middle so it stays pinned at the bottom
        self.body_area = ttk.Frame(self); self.body_area.pack(fill="both", expand=True)
        self.cut_view = ttk.Frame(self.body_area)
        self._sidebar(self.cut_view)
        self._workspace(self.cut_view)
        self.design_view = DesignTab(self.body_area, self)
        self.show_tab("cut")

    def show_tab(self, name):
        self.cut_view.pack_forget(); self.design_view.pack_forget()
        if name == "design":
            self.design_view.pack(fill="both", expand=True)
            self.design_view.on_show()
        else:
            self.cut_view.pack(fill="both", expand=True)
        # footer: CUT N PARTS on the Cut tab, Save / Save Copy… on the Design tab (all stay right of Open folder)
        for b in (self.btn_start, self.btn_save, self.btn_savecopy):
            b.pack_forget()
        if name == "design":
            self.btn_save.pack(side="right", before=self.btn_cancel)
            self.btn_savecopy.pack(side="right", padx=(8, 8), after=self.btn_save)
        else:
            self.btn_start.pack(side="right", before=self.btn_cancel)
        self.tab_cut.config(style="TabOn.TButton" if name == "cut" else "Tab.TButton")
        self.tab_design.config(style="TabOn.TButton" if name == "design" else "Tab.TButton")

    # ---- left: settings (scrollable) ----
    def _sidebar(self, parent):
        self.side = ttk.Frame(parent, style="Panel.TFrame", width=self.px(380))
        self.side.pack(side="left", fill="y"); self.side.pack_propagate(False)
        self.sc = tk.Canvas(self.side, bg=PANEL, highlightthickness=0)
        vsb = ttk.Scrollbar(self.side, orient="vertical", command=self.sc.yview)
        self.sc.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y"); self.sc.pack(side="left", fill="both", expand=True)
        self.sbody = ttk.Frame(self.sc, style="Panel.TFrame", padding=(20, 14))
        wid = self.sc.create_window((0, 0), window=self.sbody, anchor="nw")
        self.sbody.bind("<Configure>", lambda e: self.sc.configure(scrollregion=self.sc.bbox("all")))
        self.sc.bind("<Configure>", lambda e: self.sc.itemconfigure(wid, width=e.width))
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(ev, self._wheel)

        # FILM
        self.section("FILM")
        ttk.Button(self.sbody, text="📂  Choose video…", command=self.choose_video).pack(fill="x")
        self.vinfo = ttk.Label(self.sbody, text="No video selected", style="Muted.TLabel", wraplength=self.px(330))
        self.vinfo.pack(anchor="w", pady=(6, 0))

        # TRIM / SPEED / JOIN
        self.section("TRIM  \u00b7  SPEED  \u00b7  CLIPS")
        g = ttk.Frame(self.sbody, style="Panel.TFrame"); g.pack(fill="x")
        g.columnconfigure(1, weight=1); g.columnconfigure(3, weight=1)
        ttk.Label(g, text="Trim  start", style="Panel.TLabel").grid(row=0, column=0, sticky="w", pady=3, padx=(0, 8))
        ttk.Entry(g, textvariable=self.trim_start, width=8).grid(row=0, column=1, sticky="ew", pady=3)
        ttk.Label(g, text="end", style="Muted.TLabel").grid(row=0, column=2, sticky="e", pady=3, padx=(8, 6))
        ttk.Entry(g, textvariable=self.trim_end, width=8).grid(row=0, column=3, sticky="ew", pady=3)
        ttk.Label(g, text="Speed", style="Panel.TLabel").grid(row=1, column=0, sticky="w", pady=3, padx=(0, 8))
        ttk.Combobox(g, textvariable=self.speed, values=SPEEDS, width=8).grid(row=1, column=1, columnspan=3,
                                                                             sticky="ew", pady=3)
        row = ttk.Frame(self.sbody, style="Panel.TFrame"); row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="+ Add clips\u2026", command=self.add_clips).pack(side="left", fill="x", expand=True)
        for txt, cmd in (("\u25c0", lambda: self.move_clip(-1)), ("\u25b6", lambda: self.move_clip(1)),
                         ("\u2715", self.remove_clip)):
            ttk.Button(row, text=txt, style="Chip.TButton", width=3, command=cmd).pack(side="left", padx=(6, 0))
        ttk.Label(self.sbody, text="Clips play left to right in the Clips lane (drag to reorder). "
                                   "Originals are never changed.", style="Muted.TLabel",
                  wraplength=self.px(330)).pack(anchor="w", pady=(6, 0))
        self.edit_info = ttk.Label(self.sbody, text="", style="Muted.TLabel", wraplength=self.px(330))
        self.edit_info.pack(anchor="w", pady=(6, 0))

        # SPLIT
        self.section("SPLIT EVERY")
        row = ttk.Frame(self.sbody, style="Panel.TFrame"); row.pack(fill="x")
        ttk.Entry(row, textvariable=self.minutes, width=6, font=("Segoe UI", 12)).pack(side="left")
        ttk.Label(row, text="min", style="Panel.TLabel").pack(side="left", padx=(6, 10))
        for m in (1, 3, 5, 10):
            ttk.Button(row, text=str(m), style="Chip.TButton", width=3,
                       command=lambda m=m: self.minutes.set(str(m))).pack(side="left", padx=2)

        # EXPORT
        self.section("EXPORT QUALITY")
        ttk.Combobox(self.sbody, textvariable=self.quality, values=list(QUALITY_PRESETS),
                     state="readonly").pack(fill="x")
        ttk.Radiobutton(self.sbody, text="Accurate  (re-encode, exact cuts)", value="accurate",
                        variable=self.mode, style="Panel.TRadiobutton").pack(anchor="w", pady=(10, 0))
        ttk.Radiobutton(self.sbody, text="Fast  (no re-encode, original quality)", value="fast",
                        variable=self.mode, style="Panel.TRadiobutton").pack(anchor="w", pady=(4, 0))
        self.gpu_chk = ttk.Checkbutton(self.sbody, text="GPU boost (checking…)", variable=self.use_gpu,
                                       style="Panel.TCheckbutton", state="disabled")
        self.gpu_chk.pack(anchor="w", pady=(10, 0))

        # SUBTITLES
        self.section("SUBTITLES (OPTIONAL)")
        row = ttk.Frame(self.sbody, style="Panel.TFrame"); row.pack(fill="x")
        ttk.Button(row, text="Choose .srt…", command=self.choose_sub).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="✕", style="Chip.TButton", width=3, command=self.clear_sub).pack(side="left", padx=(6, 0))
        self.sinfo = ttk.Label(self.sbody, text="No subtitle file", style="Muted.TLabel", wraplength=self.px(330))
        self.sinfo.pack(anchor="w", pady=(6, 6))
        # timing fix: delay (offset) + fps drift (rate)
        tg = ttk.Frame(self.sbody, style="Panel.TFrame"); tg.pack(fill="x", pady=(0, 2))
        tg.columnconfigure(1, weight=1)
        ttk.Label(tg, text="Delay (sec)", style="Panel.TLabel").grid(row=0, column=0, sticky="w", pady=3, padx=(0, 10))
        dl = ttk.Frame(tg, style="Panel.TFrame"); dl.grid(row=0, column=1, sticky="ew", pady=3)
        ttk.Spinbox(dl, from_=-3600, to=3600, increment=0.1, textvariable=self.sub_delay,
                    width=8).pack(side="left", fill="x", expand=True)
        for txt, d in (("−0.5", -0.5), ("+0.5", 0.5), ("0", None)):
            ttk.Button(dl, text=txt, width=4, style="Chip.TButton",
                       command=lambda d=d: self._nudge_delay(d)).pack(side="left", padx=(4, 0))
        ttk.Label(tg, text="Speed / FPS", style="Panel.TLabel").grid(row=1, column=0, sticky="w", pady=3, padx=(0, 10))
        ttk.Combobox(tg, textvariable=self.sub_sync, values=list(SYNC_PRESETS)).grid(row=1, column=1, sticky="ew", pady=3)
        self.sync_info = ttk.Label(self.sbody, text="+ delay = later, − = earlier.  Speed: pick a preset or type "
                                                    "a multiplier (e.g. 1.001).", style="Muted.TLabel",
                                   wraplength=self.px(330))
        self.sync_info.pack(anchor="w", pady=(2, 8))
        ttk.Radiobutton(self.sbody, text="Burn into video", value="burn", variable=self.sub_mode,
                        style="Panel.TRadiobutton").pack(anchor="w")
        ttk.Radiobutton(self.sbody, text="Separate .srt per part", value="srt", variable=self.sub_mode,
                        style="Panel.TRadiobutton").pack(anchor="w", pady=(4, 0))
        row = ttk.Frame(self.sbody, style="Panel.TFrame"); row.pack(fill="x", pady=(10, 0))
        ttk.Combobox(row, textvariable=self.sub_font, values=SUBTITLE_FONTS, width=14).pack(side="left")
        ttk.Label(row, text="Size", style="Panel.TLabel").pack(side="left", padx=(12, 6))
        ttk.Spinbox(row, from_=10, to=40, textvariable=self.sub_size, width=4).pack(side="left")
        ttk.Label(self.sbody, text="Sinhala: Nirmala UI / Iskoola Pota, .srt saved as UTF-8",
                  style="Muted.TLabel", wraplength=self.px(330)).pack(anchor="w", pady=(6, 0))

        # SAVE TO
        self.section("SAVE TO")
        self.outlabel = ttk.Label(self.sbody, text=self.out_root, style="Panel.TLabel", wraplength=self.px(330))
        self.outlabel.pack(anchor="w")
        ttk.Button(self.sbody, text="Change folder…", command=self.choose_output).pack(fill="x", pady=(8, 0))
        ttk.Label(self.sbody, text="A new folder (filmname_parts) is made inside. Original film is never touched.",
                  style="Muted.TLabel", wraplength=self.px(330)).pack(anchor="w", pady=(6, 20))

    def section(self, text):
        ttk.Label(self.sbody, text=text, style="Section.TLabel").pack(anchor="w", pady=(16, 8))

    # ---- right: timeline + parts ----
    def _workspace(self, parent):
        ws = ttk.Frame(parent, padding=(22, 16)); ws.pack(side="left", fill="both", expand=True)

        head = ttk.Frame(ws); head.pack(fill="x")
        ttk.Label(head, text="Timeline", style="Head.TLabel").pack(side="left")
        self.summary = tk.StringVar(value="Choose a video to start")
        ttk.Label(head, textvariable=self.summary, style="Info.TLabel").pack(side="right")

        self.cliplane = tk.Canvas(ws, height=34, bg=PANEL, highlightthickness=0, cursor="hand2")
        self.cliplane.pack(fill="x", pady=(10, 0))
        self.cliplane.bind("<Configure>", lambda e: self.draw_clips())
        self.cliplane.bind("<Button-1>", self._clip_down)
        self.cliplane.bind("<B1-Motion>", self._clip_move)
        self.cliplane.bind("<ButtonRelease-1>", self._clip_up)
        self.timeline = tk.Canvas(ws, height=70, bg=PANEL, highlightthickness=0, cursor="hand2")
        self.timeline.pack(fill="x", pady=(2, 4))
        self.timeline.bind("<Configure>", lambda e: self.draw())
        self.timeline.bind("<Button-1>", self._timeline_click)
        ttk.Label(ws, text="Click a block (or a row below) to include / skip that part.",
                  style="Info.TLabel").pack(anchor="w")

        bar = ttk.Frame(ws); bar.pack(fill="x", pady=(14, 8))
        ttk.Label(bar, text="Parts", style="Head.TLabel").pack(side="left")
        ttk.Button(bar, text="Invert", style="Chip.TButton", command=self.select_invert).pack(side="right")
        ttk.Button(bar, text="None", style="Chip.TButton", command=self.select_none).pack(side="right", padx=6)
        ttk.Button(bar, text="All", style="Chip.TButton", command=self.select_all).pack(side="right")
        ttk.Button(bar, text="Apply", style="Chip.TButton", command=self.apply_range).pack(side="right", padx=(0, 14))
        e = ttk.Entry(bar, textvariable=self.range_var, width=16); e.pack(side="right", padx=6)
        e.bind("<Return>", lambda ev: self.apply_range())
        ttk.Label(bar, text="Pick parts (e.g. 1-3,5,8):", style="Info.TLabel").pack(side="right", padx=(0, 4))

        tf = ttk.Frame(ws); tf.pack(fill="both", expand=True)
        cols = (("sel", "Cut", 70), ("part", "Part", 110), ("start", "Start", 130), ("end", "End", 130),
                ("len", "Length", 110), ("subs", "Subtitle lines", 130))
        self.tree = ttk.Treeview(tf, columns=[c[0] for c in cols], show="headings", selectmode="none")
        for key, txt, w in cols:
            self.tree.heading(key, text=txt); self.tree.column(key, width=w, anchor="center")
        self.tree.tag_configure("on", foreground=TEXT)
        self.tree.tag_configure("off", foreground="#5f5f6e")
        sb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self._tree_click)

    # ---- bottom bar ----
    def _bottom(self):
        # one compact row: status | progress (fills the middle) | buttons
        foot = ttk.Frame(self, style="Panel.TFrame", padding=(18, 8)); foot.pack(side="bottom", fill="x")
        row = ttk.Frame(foot, style="Panel.TFrame"); row.pack(fill="x")
        self.status = tk.StringVar(value="Ready.")
        ttk.Label(row, textvariable=self.status, style="Status.TLabel", width=44).pack(side="left")
        self.btn_start = ttk.Button(row, text="✂  CUT", style="Accent.TButton", command=self.start)
        self.btn_start.pack(side="right")
        # Design tab: Save / Save Copy (shown instead of CUT, see show_tab)
        self.btn_save = ttk.Button(row, text="💾  Save", style="Accent.TButton", command=lambda: self.save_clip(False))
        self.btn_savecopy = ttk.Button(row, text="Save Copy…", command=lambda: self.save_clip(True))
        self.btn_cancel = ttk.Button(row, text="Cancel", command=self.cancel_job, state="disabled")
        self.btn_cancel.pack(side="right", padx=8)
        self.btn_open = ttk.Button(row, text="Open folder", command=self.open_folder, state="disabled")
        self.btn_open.pack(side="right")
        self.progress = ttk.Progressbar(row, mode="determinate", maximum=100)
        self.progress.pack(side="left", fill="x", expand=True, padx=(10, 16))

    def _wheel(self, e):
        if not str(e.widget).startswith(str(self.side)) or isinstance(e.widget, ttk.Combobox):
            return
        self.sc.yview_scroll((-1 if (e.num == 4 or e.delta > 0) else 1) * 2, "units")

    # ================= actions =================
    def px(self, n):
        return px(self, n)

    def warn_ffmpeg(self):
        messagebox.showwarning("FFmpeg needed",
            "ffmpeg / ffprobe were not found.\n\nPut ffmpeg.exe AND ffprobe.exe in the same folder as "
            "main.py (or install FFmpeg and add it to PATH), then restart.")

    def _detect_gpu(self):
        gpu = detect_gpu(self.ffmpeg)
        self.after(0, lambda: self._gpu_ready(gpu))

    def _gpu_ready(self, gpu):
        self.gpu = gpu
        if gpu:
            self.gpu_chk.config(text=f"GPU boost  ({gpu[0]} detected)", state="normal")
            self.badge.config(text=f"⚡ {gpu[0]} GPU ready")
        else:
            self.gpu_chk.config(text="GPU boost  (not available)")
            self.badge.config(text="CPU mode")
            self.use_gpu.set(False)

    def choose_video(self):
        if not self.ffprobe:
            return self.warn_ffmpeg()
        p = filedialog.askopenfilename(
            filetypes=[("Video files", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v"), ("All files", "*.*")])
        if p:
            self.load_video(p)

    def load_video(self, p):
        try:
            info = probe(self.ffprobe, p)
        except Exception as e:
            messagebox.showerror("Cannot read video", str(e)); return
        self.video, self.main_info = p, info
        main = MediaItem(p, info.duration, info.has_audio, main=True)
        k = next((k for k, it in enumerate(self.media) if it.main), None)
        if k is None:
            self.media.insert(0, main)
        else:
            self.media[k] = main                                   # new film keeps the joined clips around it
        self.vinfo.config(text=f"{Path(p).name}\n{fmt(info.duration)}  •  {info.width}×{info.height}")
        self.layout = None
        self._loading_edit = True
        self.trim_start.set(""); self.trim_end.set("")            # a new film starts untrimmed
        self._loading_edit = False
        self.rebuild_layout()
        self.status.set("Video loaded.")
        self.refresh_parts()

    # ---- trim / speed / clips -> timeline.Layout (parts are in its output time) ----
    def add_clips(self):
        """Add one or more clips; they go after the selected clip (or at the end)."""
        if not self.ffprobe:
            return self.warn_ffmpeg()
        if not self.main_info:
            messagebox.showinfo("Add clips", "Choose the film first, then add clips to join to it."); return
        paths = filedialog.askopenfilenames(title="Clips to join (intro / outro / more parts)",
            filetypes=[("Video files", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v"), ("All files", "*.*")])
        pos = (self.clip_sel + 1) if self.clip_sel is not None else len(self.media)
        for p in paths:
            try:
                info = probe(self.ffprobe, p)
            except Exception as e:
                messagebox.showerror("Cannot read video", f"{Path(p).name}\n\n{e}"); continue
            if info.duration <= 0.1:
                messagebox.showinfo("Add clips", f"{Path(p).name} is too short to join."); continue
            self.media.insert(pos, MediaItem(p, info.duration, info.has_audio))
            self.clip_sel, pos = pos, pos + 1
        if paths:
            self._edit_changed()

    def remove_clip(self):
        k = self.clip_sel
        if k is None or not (0 <= k < len(self.media)):
            messagebox.showinfo("Remove clip", "Click a clip in the Clips lane first."); return
        if self.media[k].main:
            messagebox.showinfo("Remove clip", "That is the main film - choose another video instead."); return
        self.media.pop(k)
        self.clip_sel = None
        self._edit_changed()

    def move_clip(self, delta):
        k = self.clip_sel
        if k is None or not (0 <= k + delta < len(self.media)):
            return
        self.media = move_item(self.media, k, k + delta)
        self.clip_sel = k + delta
        self._edit_changed()

    def reset_edit(self):
        self._loading_edit = True
        self.trim_start.set(""); self.trim_end.set(""); self.speed.set("1.0x")
        self.media, self.clip_sel = [], None
        self.design.video_start = self.design.video_end = 0.0     # the Video track window is baked in too
        self._loading_edit = False

    def rebuild_layout(self):
        """Read the trim / speed / join controls into self.layout and self.duration. Returns an error text or None."""
        i = self.main_info
        if not i:
            self.layout, self.duration = None, 0.0
            self.edit_info.config(text="Optional: cut away the start / end, speed up, add an intro or outro.",
                                  foreground="")
            return None
        try:
            a, b = parse_time(self.trim_start.get()), parse_time(self.trim_end.get())
            spd = parse_speed(self.speed.get())
            lay = make_sequence(self.media, trim_start=a, trim_end=b, speed=spd, size=(i.width, i.height), fps=i.fps)
        except ValueError as e:
            self.edit_info.config(text="\u26a0 " + str(e), foreground="#f59e0b")
            if self.layout is None:                                   # keep something usable
                self.layout = make_sequence([MediaItem(self.video, i.duration, i.has_audio, main=True)],
                                            size=(i.width, i.height), fps=i.fps)
                self.duration = self.layout.duration
            return str(e)
        self.layout, self.duration = lay, lay.duration
        main = lay.clips[lay.main_index]
        bits = [f"film {fmt(main.start)}\u2013{fmt(main.end)}"]
        if spd != 1.0:
            bits.append(f"{spd:g}x speed")
        if len(self.media) > 1:
            bits.append(f"{len(self.media)} clips joined")
        self.edit_info.config(text=f"Result {fmt(lay.duration)}  \u00b7  " + "  \u00b7  ".join(bits), foreground="")
        return None

    def _edit_changed(self, *_):
        if getattr(self, "_loading_edit", False):
            return
        self.rebuild_layout()
        if self.main_info:
            self.refresh_parts()
        self.draw_clips()

    # ---- Clips lane (above the parts timeline): click = select, drag = reorder ----
    def _clip_blocks(self):
        """[(index, x0, x1)] of the clip blocks in the lane (output-time widths, so speed / trim show)."""
        lay, w = self.layout, max(1, self.cliplane.winfo_width())
        if lay is None or not self.duration or len(lay.clips) != len(self.media):
            return []
        return [(k, w * o0 / self.duration, w * o1 / self.duration) for k, (_, o0, o1) in enumerate(lay.spans())]

    def _clip_at(self, x):
        for k, x0, x1 in self._clip_blocks():
            if x0 <= x <= x1:
                return k
        return None

    def _drop_index(self, x, src):
        """Where the dragged clip lands: number of other clips whose centre is left of x."""
        return sum(1 for k, x0, x1 in self._clip_blocks() if k != src and (x0 + x1) / 2 < x)

    def draw_clips(self):
        c = self.cliplane; c.delete("all")
        blocks = self._clip_blocks()
        if not blocks:
            c.create_text(8, 17, anchor="w", text="Clips  \u00b7  choose a video, then + Add clips\u2026 to join more",
                          fill=MUTED, font=("Segoe UI", 9))
            return
        h = c.winfo_height()
        for k, x0, x1 in blocks:
            it = self.media[k]
            sel = k == self.clip_sel
            c.create_rectangle(x0 + 1, 3, x1 - 1, h - 3, fill="#3a4a5c" if it.main else "#1f7a8c",
                               outline="white" if sel else PANEL2, width=2 if sel else 1)
            label = ("\u25b6 " if it.main else "") + Path(it.path).name
            room = int((x1 - x0 - 10) / 7)                            # ~7px per character at 9pt
            if room >= 3:
                c.create_text(x0 + 6, h / 2, anchor="w", fill="white", font=("Segoe UI", 9),
                              text=label if len(label) <= room else label[:max(1, room - 1)] + "\u2026")
        d = self._clip_drag
        if d and d.get("moved"):
            dst = self._drop_index(d["x"], d["src"])
            others = [b for b in blocks if b[0] != d["src"]]
            x = others[dst - 1][2] if dst > 0 and others else (others[0][1] if others else 0)
            c.create_line(x, 0, x, h, fill="#ff4d5e", width=3)

    def _clip_down(self, e):
        k = self._clip_at(e.x)
        self.clip_sel = k
        self._clip_drag = dict(src=k, x=e.x, x0=e.x, moved=False) if k is not None else None
        self.draw_clips()

    def _clip_move(self, e):
        d = self._clip_drag
        if not d:
            return
        d["x"] = e.x
        if abs(e.x - d["x0"]) > 6:
            d["moved"] = True
        self.draw_clips()

    def _clip_up(self, e):
        d, self._clip_drag = self._clip_drag, None
        if d and d["moved"] and len(self.media) > 1:
            dst = self._drop_index(e.x, d["src"])
            if dst != d["src"]:
                self.media = move_item(self.media, d["src"], dst)
                self.clip_sel = dst
                self._edit_changed()
                return
        self.draw_clips()

    def choose_sub(self):
        p = filedialog.askopenfilename(filetypes=[("Subtitles", "*.srt"), ("All files", "*.*")])
        if not p:
            return
        try:
            cues = parse_srt(p)
            assert cues
        except Exception:
            messagebox.showerror("Subtitle error", "Could not read any subtitle lines from this .srt file."); return
        self.sub_path, self.cues = p, cues
        self.sinfo.config(text=f"{Path(p).name}\n{len(cues)} lines")
        self.refresh_parts()
        self._sub_timing_changed()

    def clear_sub(self):
        self.sub_path, self.cues = "", []
        self.sinfo.config(text="No subtitle file")
        self.refresh_parts()
        self._sub_timing_changed()

    # ---- subtitle timing (delay / fps sync) ----
    def sub_timing(self):
        """(offset_sec, rate) from the two controls. Raises ValueError with a short message."""
        try:
            offset = float((self.sub_delay.get() or "0").replace(",", "."))
        except ValueError:
            raise ValueError("Delay must be a number, e.g. -1.5 or 2")
        try:
            rate = parse_rate(self.sub_sync.get())
        except ValueError:
            raise ValueError("Speed: pick a preset or type a number between 0.5 and 2.0")
        return offset, rate

    def adjusted_cues(self):
        """Cues with the timing fix applied (falls back to the raw cues if a control is invalid)."""
        if not self.cues:
            return []
        try:
            cues = adjust_cues(self.cues, *self.sub_timing())
        except ValueError:
            cues = self.cues
        return layout_cues(self.layout, cues) if self.layout else cues

    def _nudge_delay(self, d):
        try:
            cur = float((self.sub_delay.get() or "0").replace(",", "."))
        except ValueError:
            cur = 0.0
        self.sub_delay.set("0.0" if d is None else f"{cur + d:.1f}")

    def _sub_timing_changed(self, *_):
        try:
            offset, rate = self.sub_timing()
        except ValueError as e:
            self.sync_info.config(text="⚠ " + str(e), foreground="#f59e0b"); return
        self.sync_info.config(foreground="")
        if not self.cues:
            self.sync_info.config(text="+ delay = later, − = earlier.  Speed: pick a preset or type a "
                                       "multiplier (e.g. 1.001).")
        else:
            c = self.cues[0]
            new_s, new_e = c.start * rate + offset, c.end * rate + offset
            after = ("dropped (before 0:00)" if new_e <= 0 else
                     "0:00.0 (clamped)" if new_s < 0 else short_time(new_s))
            lost = len(self.cues) - len(adjust_cues(self.cues, offset, rate))
            extra = f"  ·  {lost} line{'s' if lost != 1 else ''} dropped" if lost else ""
            rate_txt = f"  ·  speed ×{rate:.5f}".rstrip("0") if rate != 1.0 else ""
            self.sync_info.config(text=f"First cue: {short_time(c.start)} → {after}{rate_txt}{extra}")
        self._update_sub_counts()

    def _update_sub_counts(self):
        """Refresh the 'Subtitle lines' column without resetting the part selection."""
        cues = self.adjusted_cues()
        for i, (a, b) in enumerate(self.parts):
            self.tree.set(str(i), "subs", len(cut_cues(cues, a, b)) if self.cues else "-")

    def choose_output(self):
        p = filedialog.askdirectory(initialdir=self.out_root)
        if p:
            self.out_root = p
            self.outlabel.config(text=p)

    # ---- parts & selection ----
    def refresh_parts(self):
        self.parts = []
        self.tree.delete(*self.tree.get_children())
        if not self.duration:
            self.selected = set(); return self.sync()
        try:
            mins = float(self.minutes.get()); assert mins > 0
        except Exception:
            self.summary.set("Type a number of minutes (for example 5)"); return self.draw()
        self.parts = make_parts(self.duration, mins)
        self.selected = set(range(len(self.parts)))          # everything selected by default
        cues = self.adjusted_cues()
        for i, (a, b) in enumerate(self.parts):
            subs = len(cut_cues(cues, a, b)) if self.cues else "-"
            self.tree.insert("", "end", iid=str(i), values=(CHECK_ON, f"Part {i + 1:02d}", fmt(a), fmt(b),
                                                            fmt(b - a), subs), tags=("on",))
        self.sync()

    def sync(self):
        """Refresh checkboxes, timeline, summary and the CUT button after any selection change."""
        for i in range(len(self.parts)):
            on = i in self.selected
            self.tree.set(str(i), "sel", CHECK_ON if on else CHECK_OFF)
            self.tree.item(str(i), tags=("on" if on else "off",))
        n = len(self.selected)
        if self.parts:
            self.summary.set(f"{n} of {len(self.parts)} parts selected  •  film {fmt(self.duration)}")
        if not self.running:
            self.btn_start.config(text=f"✂  CUT {n} PART{'S' if n != 1 else ''}" if n else "✂  CUT")
        self.draw()

    def toggle(self, i):
        self.selected ^= {i}
        self.sync()

    def select_all(self):
        self.selected = set(range(len(self.parts))); self.sync()

    def select_none(self):
        self.selected = set(); self.sync()

    def select_invert(self):
        self.selected = set(range(len(self.parts))) - self.selected; self.sync()

    def apply_range(self):
        if not self.parts:
            return
        picked = set()
        try:
            for chunk in self.range_var.get().replace(" ", "").split(","):
                if not chunk:
                    continue
                if "-" in chunk:
                    a, b = chunk.split("-"); picked.update(range(int(a), int(b) + 1))
                else:
                    picked.add(int(chunk))
        except ValueError:
            messagebox.showinfo("Pick parts", "Use numbers like:  1-3, 5, 8-10"); return
        self.selected = {n - 1 for n in picked if 1 <= n <= len(self.parts)}
        self.sync()

    def _tree_click(self, e):
        if self.tree.identify_region(e.x, e.y) != "cell":
            return
        row = self.tree.identify_row(e.y)
        if row:
            self.toggle(int(row))

    def _timeline_click(self, e):
        if not self.parts:
            return
        t = e.x / max(1, self.timeline.winfo_width()) * self.duration
        for i, (a, b) in enumerate(self.parts):
            if t < b or i == len(self.parts) - 1:
                self.toggle(i); return

    def draw(self):
        self.draw_clips()
        c = self.timeline; c.delete("all")
        if not self.parts or not self.duration:
            c.create_text(c.winfo_width() / 2, 35, text="Timeline appears here", fill=MUTED, font=("Segoe UI", 10))
            return
        w, h = c.winfo_width(), c.winfo_height()
        for i, (a, b) in enumerate(self.parts):
            x0, x1 = w * a / self.duration + 1, w * b / self.duration - 1
            on = i in self.selected
            c.create_rectangle(x0, 10, x1, h - 10, fill=ACCENT if on else DIM, outline="")
            if x1 - x0 > 22:
                c.create_text((x0 + x1) / 2, h / 2, text=str(i + 1), fill="white" if on else MUTED,
                              font=("Segoe UI", 10, "bold"))

    # ================= export =================
    def start(self):
        if self.running:
            return
        if not self.ffmpeg:
            return self.warn_ffmpeg()
        if not self.video or not self.parts:
            messagebox.showinfo("Nothing to cut", "Choose a video first."); return
        if not self.selected:
            messagebox.showinfo("No parts selected", "Tick at least one part to cut."); return

        sub_mode = self.sub_mode.get() if self.cues else "none"
        try:
            sub_offset, sub_rate = self.sub_timing()
        except ValueError as e:
            messagebox.showinfo("Subtitle timing", str(e)); return
        if sub_mode == "burn" and self.mode.get() == "fast":
            messagebox.showinfo("Switched to Accurate",
                "Burning subtitles into the video needs re-encoding, so 'Accurate' mode will be used.")
            self.mode.set("accurate")
        design = self.design if self.design.enabled else None
        if design and self.mode.get() == "fast":
            messagebox.showinfo("Switched to Accurate",
                "The design (image / text) needs re-encoding, so 'Accurate' mode will be used.")
            self.mode.set("accurate")
        if self.layout and not self.layout.simple and self.mode.get() == "fast":
            messagebox.showinfo("Switched to Accurate",
                "Changing the speed or joining a clip needs re-encoding, so 'Accurate' mode will be used.")
            self.mode.set("accurate")
        err = self.rebuild_layout()
        if err:
            messagebox.showinfo("Trim / speed / join", err); return
        try:
            size = int(self.sub_size.get())
        except Exception:
            size = DEFAULT_SUB_SIZE
        try:
            folder = unique_folder(self.out_root, Path(self.video).stem + "_parts")
        except Exception as e:
            messagebox.showerror("Folder error", str(e)); return

        opts = JobOptions(
            ffmpeg=self.ffmpeg, video=self.video, parts=list(self.parts), folder=folder,
            mode=self.mode.get(), quality=QUALITY_PRESETS[self.quality.get()],
            encoder=self.gpu[1] if (self.gpu and self.use_gpu.get()) else None,
            cues=self.cues, sub_mode=sub_mode, sub_font=self.sub_font.get() or "Nirmala UI", sub_size=size,
            sub_offset=sub_offset, sub_rate=sub_rate, selected=sorted(self.selected), design=design,
            layout=self.layout)

        self.last_folder = folder
        self._set_busy(True)
        threading.Thread(target=self._worker, args=(opts,), daemon=True).start()

    def _set_busy(self, busy):
        """Lock / unlock the footer while an export runs (CUT and Save share the progress bar + Cancel)."""
        self.running = busy
        if busy:
            self.ctl = JobControl()
            self.progress.config(value=0)
            self.btn_start.config(state="disabled", text="Working…")
            self.btn_save.config(state="disabled", text="Saving…"); self.btn_savecopy.config(state="disabled")
            self.btn_cancel.config(state="normal"); self.btn_open.config(state="disabled")
        else:
            self.btn_start.config(state="normal")
            self.btn_save.config(state="normal", text="💾  Save"); self.btn_savecopy.config(state="normal")
            self.btn_cancel.config(state="disabled"); self.btn_open.config(state="normal")

    def cancel_job(self):
        self.ctl.cancel()

    # ---- Design tab: Save / Save Copy (one edited clip) ----
    def _clip_options(self):
        """JobOptions for the clip shown in the Design tab, or None (after telling the user why)."""
        if self.running:
            return None
        if not self.ffmpeg:
            self.warn_ffmpeg(); return None
        if not self.video or not self.parts:
            messagebox.showinfo("Nothing to save", "Choose a video (or a cut clip) in the Cut tab first."); return None
        try:
            size = int(self.sub_size.get())
        except Exception:
            size = DEFAULT_SUB_SIZE
        try:
            sub_offset, sub_rate = self.sub_timing()
        except ValueError as e:
            messagebox.showinfo("Subtitle timing", str(e)); return None
        return JobOptions(
            ffmpeg=self.ffmpeg, video=self.video, parts=list(self.parts), folder=os.path.dirname(self.video),
            mode="accurate",                              # the design always needs re-encoding
            quality=QUALITY_PRESETS[self.quality.get()],
            encoder=self.gpu[1] if (self.gpu and self.use_gpu.get()) else None,
            cues=self.cues, sub_mode=self.sub_mode.get() if self.cues else "none",
            sub_font=self.sub_font.get() or "Nirmala UI", sub_size=size,
            sub_offset=sub_offset, sub_rate=sub_rate, design=self.design, layout=self.layout)

    def save_clip(self, copy):
        opts = self._clip_options()
        if not opts:
            return
        idx = min(max(0, self.design_view._idx()), len(self.parts) - 1)
        src = Path(self.video)
        single = len(self.parts) == 1
        default = edited_name(self.video, idx, len(self.parts))
        overwrite = False
        if copy:
            out = filedialog.asksaveasfilename(
                title="Save a copy of the edited clip", defaultextension=".mp4", initialdir=str(src.parent),
                initialfile=default, filetypes=[("MP4 video", "*.mp4"), ("All files", "*.*")])
            if not out:
                return
            if same_file(out, self.video):
                overwrite = True
        elif single:
            ans = messagebox.askyesnocancel(
                "Save", f"Overwrite original file?\n\n{src}\n\nYes = replace it with the edited clip\n"
                        f"No = save as {default} next to it")
            if ans is None:
                return
            overwrite = bool(ans)
            out = str(src) if overwrite else unique_path(str(src.parent / default))
        else:
            # a film split into parts: never replace the whole film with one part
            out = unique_path(str(src.parent / default))
        if overwrite and not single:
            messagebox.showinfo("Save", "This film is split into parts, so it cannot be replaced by one part.\n"
                                        "Choose another file name."); return
        out = os.path.normpath(os.path.abspath(out))
        self.last_folder = os.path.dirname(out)
        self._set_busy(True)
        self.status.set(f"Saving part {idx + 1}…" if not single else "Saving…")
        threading.Thread(target=self._save_worker, args=(opts, idx, out, overwrite), daemon=True).start()

    def _save_worker(self, opts, idx, out, overwrite):
        result, error = None, None
        try:
            result = export_single_clip(
                opts, idx, out, self.ctl,
                lambda pct, txt: self.after(0, lambda: (self.progress.config(value=pct), self.status.set(txt))),
                lambda txt: self.after(0, lambda: self.status.set(txt)))
        except Exception as ex:
            error = str(ex)
        self.after(0, lambda: self._save_finish(out, overwrite, result, error))

    def _save_finish(self, out, overwrite, result, error):
        self._set_busy(False)
        self.sync()
        if error:
            self.status.set("Stopped — error.")
            messagebox.showerror("Save error", error[-1800:])
        elif result == "cancelled":
            self.status.set("Cancelled — nothing was changed.")
        else:
            self.progress.config(value=100)
            if overwrite:
                self.reset_edit()                         # trim / speed / join are now baked into the file
                self.load_video(out)                      # the clip changed: re-read its length / parts
                self.design_view.on_show()
            self.status.set(f"Saved — {out}")
            messagebox.showinfo("Saved", f"Edited clip saved:\n{out}")

    def _worker(self, opts):
        result, error = None, None
        try:
            result = run_job(opts, self.ctl,
                             lambda pct, txt: self.after(0, lambda: (self.progress.config(value=pct), self.status.set(txt))),
                             lambda txt: self.after(0, lambda: self.status.set(txt)))
        except Exception as ex:
            error = str(ex)
        self.after(0, lambda: self._finish(len(opts.selected), result, error))

    def _finish(self, total, result, error):
        self._set_busy(False)
        self.sync()
        if error:
            self.status.set("Stopped — error.")
            messagebox.showerror("Cut error", error[-1800:])
        elif result == "cancelled":
            self.status.set("Cancelled.")
        else:
            self.progress.config(value=100)
            self.status.set(f"Done — {total} part{'s' if total != 1 else ''} saved.")
            messagebox.showinfo("Done", f"{total} part{'s' if total != 1 else ''} saved in:\n{self.last_folder}")

    def open_folder(self):
        if not self.last_folder:
            return
        if sys.platform.startswith("win"):
            os.startfile(self.last_folder)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", self.last_folder])
        else:
            subprocess.Popen(["xdg-open", self.last_folder])