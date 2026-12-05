import copy, os, sys, subprocess, threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from dataclasses import replace
from pathlib import Path

from ..config import (APP_NAME, BG, PANEL, BORDER, TEXT, MUTED, ACCENT, DIM, WARNING, FONT, QUALITY_PRESETS,
                      DEFAULT_QUALITY, SUBTITLE_FONTS, DEFAULT_SUB_SIZE)
from frontend.theme import TOKENS, size as token_size
from ..utils import find_tool, fmt, unique_folder
from ..ffmpeg_tools import probe, detect_gpu, JobControl
from ..splitter import make_parts
from ..timeline import make_sequence, MediaItem, layout_cues, parse_time, parse_speed, SPEEDS
from ..subtitles import parse_srt, cut_cues, adjust_cues, parse_rate, short_time, SYNC_PRESETS
from ..job import (JobOptions, run_job, export_single_clip, edited_name, unique_path, same_file, source_paths,
                   exported_parts, design_batch_jobs, run_design_batch, cut_and_save_options,
                   completion_summary)
from .styles import apply_styles
from ..design import Design, normalize_part_labels
from .design_tab import DesignTab
from .widgets import px, Rail, Drawer, CompletionDialog

CHECK_ON, CHECK_OFF = "☑", "☐"
# left rail: tool key -> (view, drawer page)
TOOLS = {"cut": ("cut", "film"), "subs": ("cut", "subs"), "export": ("cut", "export"),
         "design": ("design", "design"), "clips": ("design", "clips")}
RAIL_ITEMS = [("cut", "\u2702", "Cut"), ("subs", "\U0001F4AC", "Subtitles"), ("export", "\u2699", "Export"), None,
              ("design", "\U0001F3A8", "Design"), ("clips", "\U0001F39E", "Clips")]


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
        self.layout = None                          # timeline.Layout: trim / speed (parts use its time)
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
        # [ rail | drawer | workspace ]  over a slim footer
        self.view, self.tool = None, None
        self.rail = Rail(self, RAIL_ITEMS, self.open_tool, self.px(token_size(TOKENS["rail-width"], 78)))
        self.rail.pack(side="left", fill="y")
        self._bottom()   # created before the middle so it stays pinned at the bottom
        self.body_area = ttk.Frame(self); self.body_area.pack(fill="both", expand=True)
        self.cut_view = ttk.Frame(self.body_area)
        self._sidebar(self.cut_view)
        self.cut_drawer.before = self._workspace(self.cut_view)
        self.design_view = DesignTab(self.body_area, self)
        self.open_tool("cut")

    def drawer_width(self):
        return self.px(token_size(TOKENS["drawer-width"], 340))

    def open_tool(self, key):
        """Rail click: switch to the tool's view and open its drawer; clicking the active tool again
        collapses / re-opens the drawer (more room for the preview and the tracks)."""
        view, page = TOOLS[key]
        drawer = self.cut_drawer if view == "cut" else self.design_view.drawer
        if key == self.tool and view == self.view and drawer.is_open:
            drawer.hide()
        else:
            if view != self.view:
                self.show_tab(view)
            drawer.show(page)
        self.tool = key
        self.rail.set_active(key, drawer.is_open)

    def _drawer_closed(self):
        self.rail.set_active(self.tool, False)

    def show_tab(self, name):
        self.cut_view.pack_forget(); self.design_view.pack_forget()
        self.view = name
        if name == "design":
            self.design_view.pack(fill="both", expand=True)
            self.design_view.on_show()
        else:
            self.cut_view.pack(fill="both", expand=True)
        # footer: CUT N PARTS on the Cut tab, Save / Save Copy… on the Design tab (all stay right of Open folder)
        for b in (self.btn_start, self.btn_cutsave, self.btn_save, self.btn_savecopy, self.btn_saveall):
            b.pack_forget()
        if name == "design":
            self.btn_save.pack(side="right", before=self.btn_cancel)
            self.btn_savecopy.pack(side="right", padx=(8, 8), after=self.btn_save)
            self.btn_saveall.pack(side="right", padx=(8, 0), after=self.btn_savecopy)
        else:
            self.btn_start.pack(side="right", before=self.btn_cancel)
            self.btn_cutsave.pack(side="right", padx=(8, 8), after=self.btn_start)
        self.update_footer()

    def update_footer(self):
        """Design tab showing the film's parts (not cut yet): the batch button is Cut & Save."""
        film = self.view == "design" and self.design_view.mode() == "film" and bool(self.parts)
        if not self.running:
            self.btn_saveall.config(text="🎨  Cut & Save" if film else "Save All Parts")

    # ---- left: settings (scrollable) ----
    def _sidebar(self, parent):
        """Cut tools as drawer pages: Film (video, trim, speed, split), Subtitles, Export (quality, save to)."""
        self.cut_drawer = Drawer(parent, self.drawer_width(), on_close=self._drawer_closed)
        self.sbody = self.cut_drawer.add_page("film", "Cut")

        # FILM
        self.section("FILM")
        ttk.Button(self.sbody, text="📂  Choose video…", command=self.choose_video).pack(fill="x")
        self.vinfo = ttk.Label(self.sbody, text="No video", style="Muted.TLabel", wraplength=self.px(290))
        self.vinfo.pack(anchor="w", pady=(6, 0))

        # TRIM / SPEED
        self.section("TRIM  \u00b7  SPEED")
        g = ttk.Frame(self.sbody, style="Panel.TFrame"); g.pack(fill="x")
        g.columnconfigure(1, weight=1); g.columnconfigure(3, weight=1)
        ttk.Label(g, text="Trim  start", style="Panel.TLabel").grid(row=0, column=0, sticky="w", pady=3, padx=(0, 8))
        ttk.Entry(g, textvariable=self.trim_start, width=8).grid(row=0, column=1, sticky="ew", pady=3)
        ttk.Label(g, text="end", style="Muted.TLabel").grid(row=0, column=2, sticky="e", pady=3, padx=(8, 6))
        ttk.Entry(g, textvariable=self.trim_end, width=8).grid(row=0, column=3, sticky="ew", pady=3)
        ttk.Label(g, text="Speed", style="Panel.TLabel").grid(row=1, column=0, sticky="w", pady=3, padx=(0, 8))
        ttk.Combobox(g, textvariable=self.speed, values=SPEEDS, width=8).grid(row=1, column=1, columnspan=3,
                                                                             sticky="ew", pady=3)
        self.edit_info = ttk.Label(self.sbody, text="", style="Muted.TLabel", wraplength=self.px(290))
        self.edit_info.pack(anchor="w", pady=(6, 0))

        # SPLIT
        self.section("SPLIT EVERY")
        row = ttk.Frame(self.sbody, style="Panel.TFrame"); row.pack(fill="x")
        ttk.Entry(row, textvariable=self.minutes, width=6, font=(FONT, 12)).pack(side="left")
        ttk.Label(row, text="min", style="Panel.TLabel").pack(side="left", padx=(6, 10))
        for m in (1, 3, 5, 10):
            ttk.Button(row, text=str(m), style="Chip.TButton", width=3,
                       command=lambda m=m: self.minutes.set(str(m))).pack(side="left", padx=2)

        # EXPORT
        self.sbody = self.cut_drawer.add_page("export", "Export")
        self.section("QUALITY")
        ttk.Combobox(self.sbody, textvariable=self.quality, values=list(QUALITY_PRESETS),
                     state="readonly").pack(fill="x")
        ttk.Radiobutton(self.sbody, text="Accurate  (re-encode, exact cuts)", value="accurate",
                        variable=self.mode, style="Panel.TRadiobutton").pack(anchor="w", pady=(10, 0))
        ttk.Radiobutton(self.sbody, text="Fast  (no re-encode, original quality)", value="fast",
                        variable=self.mode, style="Panel.TRadiobutton").pack(anchor="w", pady=(4, 0))
        self.gpu_chk = ttk.Checkbutton(self.sbody, text="GPU boost (checking…)", variable=self.use_gpu,
                                       style="Panel.TCheckbutton", state="disabled")
        self.gpu_chk.pack(anchor="w", pady=(10, 0))
        self.section("DESIGN")
        ttk.Button(self.sbody, text="🎨  Add Design", command=self.add_design).pack(fill="x")

        # SUBTITLES
        self.sbody = self.cut_drawer.add_page("subs", "Subtitles")
        self.section("FILE")
        row = ttk.Frame(self.sbody, style="Panel.TFrame"); row.pack(fill="x")
        ttk.Button(row, text="Choose .srt…", command=self.choose_sub).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="✕", style="Chip.TButton", width=3, command=self.clear_sub).pack(side="left", padx=(6, 0))
        self.sinfo = ttk.Label(self.sbody, text="No subtitle file", style="Muted.TLabel", wraplength=self.px(290))
        self.sinfo.pack(anchor="w", pady=(6, 6))
        # timing fix: delay (offset) + fps drift (rate)
        self.section("TIMING")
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
        self.sync_info = ttk.Label(self.sbody, text="", style="Muted.TLabel", wraplength=self.px(290))
        self.sync_info.pack(anchor="w", pady=(2, 0))
        self.section("OUTPUT")
        ttk.Radiobutton(self.sbody, text="Burn into video", value="burn", variable=self.sub_mode,
                        style="Panel.TRadiobutton").pack(anchor="w")
        ttk.Radiobutton(self.sbody, text="Separate .srt per part", value="srt", variable=self.sub_mode,
                        style="Panel.TRadiobutton").pack(anchor="w", pady=(4, 0))
        row = ttk.Frame(self.sbody, style="Panel.TFrame"); row.pack(fill="x", pady=(10, 0))
        ttk.Combobox(row, textvariable=self.sub_font, values=SUBTITLE_FONTS, width=14).pack(side="left")
        ttk.Label(row, text="Size", style="Panel.TLabel").pack(side="left", padx=(12, 6))
        ttk.Spinbox(row, from_=10, to=40, textvariable=self.sub_size, width=4).pack(side="left")

        # SAVE TO
        self.section("SAVE TO")
        self.outlabel = ttk.Label(self.sbody, text=self.out_root, style="Muted.TLabel", wraplength=self.px(290))
        self.outlabel.pack(anchor="w")
        ttk.Button(self.sbody, text="Change folder…", command=self.choose_output).pack(fill="x", pady=(8, 0))

    def section(self, text):
        first = not self.sbody.winfo_children()
        ttk.Label(self.sbody, text=text, style="Section.TLabel").pack(anchor="w", pady=(6 if first else 22, 8))

    # ---- right: timeline + parts ----
    def _workspace(self, parent):
        ws = ttk.Frame(parent, padding=(26, 20)); ws.pack(side="left", fill="both", expand=True)

        head = ttk.Frame(ws); head.pack(fill="x")
        ttk.Label(head, text="Timeline", style="Head.TLabel").pack(side="left")
        self.summary = tk.StringVar(value="Choose a video to start")
        ttk.Label(head, textvariable=self.summary, style="Info.TLabel").pack(side="right")

        self.timeline = tk.Canvas(ws, height=70, bg=PANEL, highlightthickness=0, cursor="hand2")
        self.timeline.pack(fill="x", pady=(12, 4))
        self.timeline.bind("<Configure>", lambda e: self.draw())
        self.timeline.bind("<Button-1>", self._timeline_click)

        bar = ttk.Frame(ws); bar.pack(fill="x", pady=(14, 8))
        ttk.Label(bar, text="Parts", style="Head.TLabel").pack(side="left")
        ttk.Button(bar, text="Invert", style="Chip.TButton", command=self.select_invert).pack(side="right")
        ttk.Button(bar, text="None", style="Chip.TButton", command=self.select_none).pack(side="right", padx=6)
        ttk.Button(bar, text="All", style="Chip.TButton", command=self.select_all).pack(side="right")
        ttk.Button(bar, text="Apply", style="Chip.TButton", command=self.apply_range).pack(side="right", padx=(0, 14))
        e = ttk.Entry(bar, textvariable=self.range_var, width=16); e.pack(side="right", padx=6)
        e.bind("<Return>", lambda ev: self.apply_range())
        ttk.Label(bar, text="Range", style="Info.TLabel").pack(side="right", padx=(0, 4))

        tf = ttk.Frame(ws); tf.pack(fill="both", expand=True)
        ws_ret = ws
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
        return ws_ret

    # ---- bottom bar ----
    def _bottom(self):
        # one compact row: status | progress (fills the middle) | buttons
        foot = ttk.Frame(self, style="Panel.TFrame", padding=(18, 10)); foot.pack(side="bottom", fill="x")
        tk.Frame(self, bg=BORDER, height=1).pack(side="bottom", fill="x")             # hairline above the footer
        row = ttk.Frame(foot, style="Panel.TFrame"); row.pack(fill="x")
        self.status = tk.StringVar(value="Ready.")
        ttk.Label(row, textvariable=self.status, style="Status.TLabel", width=44).pack(side="left")
        self.btn_start = ttk.Button(row, text="✂  CUT", style="Accent.TButton", command=self.start)
        self.btn_start.pack(side="right")
        # Design tab: Save / Save Copy (shown instead of CUT, see show_tab)
        self.btn_save = ttk.Button(row, text="💾  Save", style="Accent.TButton", command=lambda: self.save_clip(False))
        self.btn_savecopy = ttk.Button(row, text="Save Copy…", command=lambda: self.save_clip(True))
        self.btn_saveall = ttk.Button(row, text="Save All Parts", command=self.save_all_parts)
        # Cut tab: cut + design every ticked part in one go (shown next to CUT, see show_tab)
        self.btn_cutsave = ttk.Button(row, text="🎨  Cut & Save", command=self.cut_and_save)
        self.btn_cancel = ttk.Button(row, text="Cancel", command=self.cancel_job, state="disabled")
        self.btn_cancel.pack(side="right", padx=8)
        self.btn_open = ttk.Button(row, text="Open folder", command=self.open_folder, state="disabled")
        self.btn_open.pack(side="right")
        self.progress = ttk.Progressbar(row, mode="determinate", maximum=100)
        self.progress.pack(side="left", fill="x", expand=True, padx=(10, 16))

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
            self.rail.badge.config(text=f"\u26a1 {gpu[0]}\nGPU")
        else:
            self.gpu_chk.config(text="GPU boost  (not available)")
            self.rail.badge.config(text="CPU")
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
        self.vinfo.config(text=f"{Path(p).name}\n{fmt(info.duration)}  •  {info.width}×{info.height}")
        self.layout = None
        self._loading_edit = True
        self.trim_start.set(""); self.trim_end.set("")            # a new film starts untrimmed
        self._loading_edit = False
        self.rebuild_layout()
        self.status.set("Video loaded.")
        self.refresh_parts()

    # ---- trim / speed -> timeline.Layout (parts are in its output time) ----
    def rebuild_layout(self):
        """Read the trim / speed controls into self.layout and self.duration. Returns an error text or None."""
        i = self.main_info
        if not i:
            self.layout, self.duration = None, 0.0
            self.edit_info.config(text="", foreground="")
            return None
        try:
            a, b = parse_time(self.trim_start.get()), parse_time(self.trim_end.get())
            spd = parse_speed(self.speed.get())
            film = [MediaItem(self.video, i.duration, i.has_audio, main=True)]       # the Cut tab edits ONE film
            lay = make_sequence(film, trim_start=a, trim_end=b, speed=spd, size=(i.width, i.height), fps=i.fps)
        except ValueError as e:
            self.edit_info.config(text="\u26a0 " + str(e), foreground=WARNING)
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
        self.edit_info.config(text=f"Result {fmt(lay.duration)}  \u00b7  " + "  \u00b7  ".join(bits), foreground="")
        return None

    def _edit_changed(self, *_):
        if getattr(self, "_loading_edit", False):
            return
        self.rebuild_layout()
        if self.main_info:
            self.refresh_parts()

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
            self.sync_info.config(text="⚠ " + str(e), foreground=WARNING); return
        self.sync_info.config(foreground="")
        if not self.cues:
            self.sync_info.config(text="")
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
        if hasattr(self, "design_view"):
            self.design_view.sync_film_ticks()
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
        c = self.timeline; c.delete("all")
        if not self.parts or not self.duration:
            c.create_text(c.winfo_width() / 2, 35, text="No video", fill=MUTED, font=(FONT, 10))
            return
        w, h = c.winfo_width(), c.winfo_height()
        for i, (a, b) in enumerate(self.parts):
            x0, x1 = w * a / self.duration + 1, w * b / self.duration - 1
            on = i in self.selected
            c.create_rectangle(x0, 10, x1, h - 10, fill=ACCENT if on else DIM, outline="")
            if x1 - x0 > 22:
                c.create_text((x0 + x1) / 2, h / 2, text=str(i + 1), fill="white" if on else MUTED,
                              font=(FONT, 10, "bold"))

    # ================= export =================
    def cut_and_save(self):
        """Cut & Save: cut every ticked part from the film (subtitles as set) AND draw the active design on it,
        each part with its own Part 1 / Part 2 ... - one pipeline, nothing to upload. Originals are only read."""
        self.start(with_design=True)

    def start(self, with_design=False):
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
        if with_design:
            shown = self.design_view.label_index() if self.design_view.mode() == "film" else 0
            if normalize_part_labels(self.design, shown, len(self.parts)):   # preview shows the same numbering
                self.design_view.reload_layers()
            self.mode.set("accurate")                     # the design always needs re-encoding
        if sub_mode == "burn" and self.mode.get() == "fast":
            messagebox.showinfo("Switched to Accurate",
                "Burning subtitles into the video needs re-encoding, so 'Accurate' mode will be used.")
            self.mode.set("accurate")
        design = self.design if (self.design.enabled and not with_design) else None
        if design and self.mode.get() == "fast":
            messagebox.showinfo("Switched to Accurate",
                "The design (image / text) needs re-encoding, so 'Accurate' mode will be used.")
            self.mode.set("accurate")
        if self.layout and not self.layout.simple and self.mode.get() == "fast":
            messagebox.showinfo("Switched to Accurate",
                "Changing the speed needs re-encoding, so 'Accurate' mode will be used.")
            self.mode.set("accurate")
        err = self.rebuild_layout()
        if err:
            messagebox.showinfo("Trim / speed", err); return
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
        if with_design:
            opts = cut_and_save_options(opts, self.design, shown)

        self.last_folder = folder
        self._cutting = exported_parts(opts)          # PartClip per part, ready for Add Design when it is done
        self._designed = bool(opts.design)           # parts already carry a design -> no "open in Design?" prompt
        self._done = dict(kind="cut_design" if opts.design else "cut", indices=sorted(self.selected),
                          total=len(self.parts), mode=opts.mode, sub_mode=sub_mode, quality=self.quality.get(),
                          canvas=opts.design.canvas if opts.design else "")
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
            self.btn_saveall.config(state="disabled"); self.btn_cutsave.config(state="disabled")
            self.btn_cancel.config(state="normal"); self.btn_open.config(state="disabled")
        else:
            self.btn_start.config(state="normal")
            self.btn_save.config(state="normal", text="💾  Save"); self.btn_savecopy.config(state="normal")
            self.btn_saveall.config(state="normal"); self.btn_cutsave.config(state="normal")
            self.btn_cancel.config(state="disabled"); self.btn_open.config(state="normal")

    def cancel_job(self):
        self.ctl.cancel()

    # ---- Design tab: Save / Save Copy (one edited clip, never over the original) ----
    def _clip_options(self):
        """(JobOptions, part_index, source_path) for the clip shown in the Design tab, or None (after telling
        the user why). Clips placed on the Design timeline are exported as ONE video in their timeline order
        (whole clips, without the Cut tab trim / speed / subtitles)."""
        if self.running:
            return None
        if not self.ffmpeg:
            self.warn_ffmpeg(); return None
        dv = self.design_view
        lay = dv.seq_layout()
        pc = dv.active_part()
        if not lay and not pc and (not self.video or not self.parts):
            messagebox.showinfo("Nothing to save", "Place clips on the Design timeline, or choose a video in the "
                                                   "Cut tab."
                                ); return None
        try:
            size = int(self.sub_size.get())
        except Exception:
            size = DEFAULT_SUB_SIZE
        try:
            sub_offset, sub_rate = self.sub_timing()
        except ValueError as e:
            messagebox.showinfo("Subtitle timing", str(e)); return None
        opts = JobOptions(
            ffmpeg=self.ffmpeg, video=self.video, parts=list(self.parts), folder=os.path.dirname(self.video or "."),
            mode="accurate",                              # the design always needs re-encoding
            quality=QUALITY_PRESETS[self.quality.get()],
            encoder=self.gpu[1] if (self.gpu and self.use_gpu.get()) else None,
            cues=self.cues, sub_mode=self.sub_mode.get() if self.cues else "none",
            sub_font=self.sub_font.get() or "Nirmala UI", sub_size=size,
            sub_offset=sub_offset, sub_rate=sub_rate, design=copy.deepcopy(self.design), layout=self.layout)
        if lay:
            first = lay.clips[0].path
            opts = replace(opts, video=first, parts=[(0.0, lay.duration)], folder=os.path.dirname(first),
                           layout=lay, cues=None, sub_mode="none", part_label=0, part_total=1)
            return opts, 0, first
        if pc:                                            # a cut part: its own {part} / {total} + its .srt
            opts = design_batch_jobs(opts, [pc], os.path.dirname(pc.path))[0][0]
            return opts, 0, pc.path
        return opts, min(max(0, dv._idx()), len(self.parts) - 1), self.video

    # ---- Cut -> Design: Add Design + Save All Parts ----
    def add_design(self):
        """Cut tab -> Design, never a premature upload prompt:
        - film loaded, its parts not cut yet: design the film's own parts in the Design tab, then Cut & Save;
        - this film was just cut (plain parts): load those part files (real part numbers, in order);
        - no film at all: pick part files (Part_01.mp4 ...) by hand."""
        dv = self.design_view
        cut = [c for c in getattr(self, "last_cut_parts", []) if os.path.isfile(c.path)]
        if cut and getattr(self, "last_cut_video", "") != self.video:
            cut = []
        if self.video and self.parts and not cut:
            if normalize_part_labels(self.design, 0, len(self.parts)):   # typed "Part 1" -> numbered per part
                dv.reload_layers()
            dv.show_film_parts()
            self.open_tool("design")
            self.status.set(f"{len(self.parts)} film parts in Design  ·  then Cut & Save")
            return
        if not cut:
            self.open_tool("clips")
            dv.add_clips()
            return
        n = dv.load_parts(cut)
        self.open_tool("design")
        self.status.set(f"{n} part{'s' if n != 1 else ''} loaded in Design.")

    def save_all_parts(self):
        """Export every ticked part with the active design (each with its own {part} / {total}) into a new
        'Design' folder next to the parts. Originals are only read."""
        if self.running:
            return
        if not self.ffmpeg:
            return self.warn_ffmpeg()
        if self.design_view.mode() == "film" and self.parts:        # film parts not cut yet -> Cut & Save
            return self.cut_and_save()
        parts = self.design_view.batch_selection()
        if not parts:
            messagebox.showinfo("Save All Parts", "Load cut parts first (Export → Add Design) and tick the parts "
                                                  "to export."); return
        try:
            size = int(self.sub_size.get())
        except Exception:
            size = DEFAULT_SUB_SIZE
        try:
            folder = unique_folder(os.path.dirname(parts[0].path), "Design")
        except Exception as e:
            messagebox.showerror("Folder error", str(e)); return
        base = JobOptions(
            ffmpeg=self.ffmpeg, video=parts[0].path, parts=[(0.0, parts[0].duration)], folder=folder,
            quality=QUALITY_PRESETS[self.quality.get()],
            encoder=self.gpu[1] if (self.gpu and self.use_gpu.get()) else None,
            sub_font=self.sub_font.get() or "Nirmala UI", sub_size=size, design=copy.deepcopy(self.design))
        jobs = design_batch_jobs(base, parts, folder)
        self.last_folder = folder
        self._done = dict(kind="design", indices=[c.index for c in parts], total=parts[0].total,
                          canvas=self.design.canvas, srt_count=sum(o.sub_mode == "srt" for o, _ in jobs))
        self._set_busy(True)
        self.status.set(f"Designing {len(jobs)} parts…")
        threading.Thread(target=self._batch_worker, args=(jobs,), daemon=True).start()

    def _batch_worker(self, jobs):
        result, error = None, None
        try:
            result = run_design_batch(
                jobs, self.ctl,
                lambda pct, txt: self.after(0, lambda: (self.progress.config(value=pct), self.status.set(txt))),
                lambda txt: self.after(0, lambda: self.status.set(txt)))
        except Exception as ex:
            error = str(ex)
        self.after(0, lambda: self._batch_finish(len(jobs), result, error))

    def _batch_finish(self, total, result, error):
        self._set_busy(False)
        self.sync()
        if error:
            self.status.set("Stopped — error.")
            messagebox.showerror("Save All Parts", error[-1800:])
        elif result == "cancelled":
            self.status.set("Cancelled — finished parts are kept, originals untouched.")
        else:
            self.progress.config(value=100)
            self.status.set(f"Done — {total} designed part{'s' if total != 1 else ''} saved.")
            self.show_done(folder=self.last_folder)

    def save_clip(self, save_copy):
        r = self._clip_options()
        if not r:
            return
        opts, idx, source = r
        src = Path(source)
        default = edited_name(source, idx, len(opts.parts))
        if save_copy:
            out = filedialog.asksaveasfilename(
                title="Save a copy of the edited clip", defaultextension=".mp4", initialdir=str(src.parent),
                initialfile=default, filetypes=[("MP4 video", "*.mp4"), ("All files", "*.*")])
            if not out:
                return
            if any(same_file(out, p) for p in source_paths(opts)):
                messagebox.showinfo("Save Copy", "The original video is never replaced.\n"
                                                 "Choose another file name."); return
        else:
            out = unique_path(str(src.parent / default))  # <name>_edited.mp4 next to the original
        out = os.path.normpath(os.path.abspath(out))
        self.last_folder = os.path.dirname(out)
        label = opts.part_label if opts.part_label is not None else idx
        self._done = dict(kind="design", indices=[label], canvas=self.design.canvas, file=out,
                          clip=self.design_view.video_label())
        self._set_busy(True)
        self.status.set(f"Saving {Path(out).name}…")
        threading.Thread(target=self._save_worker, args=(opts, idx, out), daemon=True).start()

    def _save_worker(self, opts, idx, out):
        result, error = None, None
        try:
            result = export_single_clip(
                opts, idx, out, self.ctl,
                lambda pct, txt: self.after(0, lambda: (self.progress.config(value=pct), self.status.set(txt))),
                lambda txt: self.after(0, lambda: self.status.set(txt)), protect_source=True)
        except Exception as ex:
            error = str(ex)
        self.after(0, lambda: self._save_finish(out, result, error))

    def _save_finish(self, out, result, error):
        self._set_busy(False)
        self.sync()
        if error:
            self.status.set("Stopped — error.")
            messagebox.showerror("Save error", error[-1800:])
        elif result == "cancelled":
            self.status.set("Cancelled — nothing was changed.")
        else:
            self.progress.config(value=100)
            self.status.set(f"Saved — {Path(out).name}")
            self.show_done()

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
            if getattr(self, "_designed", False):         # Cut & Save: the parts already carry the design
                self.last_cut_parts = []
                return self.show_done(folder=self.last_folder)
            self.last_cut_parts, self.last_cut_video = list(getattr(self, "_cutting", [])), self.video
            self.show_done(folder=self.last_folder, actions=[("🎨  Open in Design", self.add_design)])

    def show_done(self, folder="", actions=()):
        """Mode-aware completion card (Cut / Cut & Save / Design) built from what start() / save_* recorded."""
        info = dict(getattr(self, "_done", None) or dict(kind="cut", indices=[]))
        summary = completion_summary(info.pop("kind"), info.pop("indices"), folder, **info)
        self._done = None
        return CompletionDialog(self, summary, on_open=self.open_folder, actions=actions)

    def open_folder(self):
        if not self.last_folder:
            return
        if sys.platform.startswith("win"):
            os.startfile(self.last_folder)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", self.last_folder])
        else:
            subprocess.Popen(["xdg-open", self.last_folder])