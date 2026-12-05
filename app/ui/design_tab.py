import copy, os, sys, tempfile, threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog, messagebox
from dataclasses import replace
from pathlib import Path

from ..config import BG, PANEL, PANEL2, BORDER, MUTED, TEXT, ACCENT, ACCENT_HOVER, FONT
from ..design import (CANVASES, FONTS, VIDEO_FITS, HANDLES, Layer, Design, render_preview, resolve, active_at,
                      image_size, video_box, drag_scale, anchor_pct, center_snap, part_number_from_name,
                      normalize_part_labels)
from ..job import PartClip
from ..ffmpeg_tools import probe, VideoInfo
from ..timeline import (MediaItem, join_clips, insert_item, move_item, sequence_duration)
from ..utils import fmt, natural_key
from .widgets import px, Drawer
from .tracks import TrackTimeline, mmss

VIDEO_TYPES = [("Video files", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v"), ("All files", "*.*")]
IMG_TYPES = [("Images", "*.png *.jpg *.jpeg *.webp *.bmp"), ("All files", "*.*")]
if sys.platform.startswith("win"):
    HANDLE_CURSOR = {"nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw",
                     "e": "size_we", "w": "size_we", "n": "size_ns", "s": "size_ns"}
else:
    HANDLE_CURSOR = {"nw": "top_left_corner", "se": "bottom_right_corner", "ne": "top_right_corner",
                     "sw": "bottom_left_corner", "e": "sb_h_double_arrow", "w": "sb_h_double_arrow",
                     "n": "sb_v_double_arrow", "s": "sb_v_double_arrow"}
CORNERS = ("nw", "ne", "se", "sw")
GUIDE = "#22d3ee"                             # centre snap guide lines on the preview


def _dprop(name):
    return property(lambda s: getattr(s.tab.design, name), lambda s, v: setattr(s.tab.design, name, v))


class _VideoTarget:
    """Lets the preview drag / resize / nudge code and the tracks timeline treat the video like a layer:
    x / y / size / w / h map to design.video_x / video_y / video_size / video_w / video_h,
    start / end to design.video_start / video_end (the Video track bar)."""
    id, kind, name = "video", "video", "Video"

    def __init__(self, tab):
        self.tab = tab

    x, y, size = _dprop("video_x"), _dprop("video_y"), _dprop("video_size")
    w, h = _dprop("video_w"), _dprop("video_h")
    start, end = _dprop("video_start"), _dprop("video_end")


class DesignTab(ttk.Frame):
    """Second tab: layers as tracks on a timeline + a preview where items can be dragged and resized."""

    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.sel = None                        # id of the selected layer
        self.video_on = False                  # True = the video itself is the drag / nudge target
        self.vtarget = _VideoTarget(self)
        self.clips = []                        # [(path, VideoInfo)] the clip list (bin) of this tab
        self.seq, self.seq_sel = [], None      # timeline.MediaItem placed on the timeline / selected block
        self._bin_drag = None
        self.part_of, self._named = {}, set()  # list path key -> PartClip (cut parts) / keys numbered from the name
        self.export_vars = {}                  # list path key -> BooleanVar (ticked for Save All Parts)
        self.film_first, self._film_vars = False, {}   # True = show the film's parts (Cut & Save) before the rest
        self.cur_time, self._time_init = 0.0, False    # playhead, seconds inside the previewed part
        self.max_dim, self._area = 520, (400, 520)
        self.pv_scale, self._pv_W = 1.0, 1080
        self._loading = False
        self._pv_job, self._pv_busy, self._pv_again = None, False, False
        self._pv_img, self._pv_n = None, 0
        self._ghost, self._pdrag = None, None
        self._guides = (False, False)          # (vertical centre line, horizontal centre line) while dragging
        self._fonts = {}
        self._tmp = tempfile.mkdtemp(prefix="mcp_ui_")

        self.enabled = tk.BooleanVar(value=False)
        self.canvas_var = tk.StringVar()
        # position / size are set on the preview (drag, 8 handles, arrow keys) and start / end on the track
        # bars; both write straight into the Design / Layer, so they have no entry boxes here
        self.bgc, self.vfit = tk.StringVar(value="black"), tk.StringVar(value="fill")
        self.l_name, self.l_path = tk.StringVar(), tk.StringVar()
        self.l_color, self.l_font = tk.StringVar(), tk.StringVar()
        self.l_box, self.l_boxcolor = tk.StringVar(), tk.StringVar()
        self.pv_part = tk.StringVar()
        self.time_var = tk.DoubleVar(value=0.0)

        self._build()
        self._load_settings()
        self.reload_layers()
        for v in (self.enabled, self.canvas_var, self.bgc, self.vfit):
            v.trace_add("write", self._settings_changed)
        for v in (self.l_name, self.l_path,
                  self.l_color, self.l_font, self.l_box, self.l_boxcolor):
            v.trace_add("write", self._layer_changed)

    @property
    def design(self):
        return self.app.design

    # ================= layout =================
    def _build(self):
        # left: a drawer opened from the rail - page "design" (output, selected layer, template), page "clips"
        self.drawer = Drawer(self, self.app.drawer_width(), on_close=self.app._drawer_closed)
        pages = {"design": self.drawer.add_page("design", "Design"), "clips": self.drawer.add_page("clips", "Clips")}
        b = pages["design"]

        def sec(text):
            first = not b.winfo_children()
            ttk.Label(b, text=text, style="Group.TLabel").pack(anchor="w", pady=(6 if first else 22, 10))

        def grid(parent):
            """4-column form: caption | field | caption | field  (fields stretch)."""
            g = ttk.Frame(parent, style="Panel.TFrame"); g.pack(fill="x")
            g.columnconfigure(1, weight=1, uniform="f"); g.columnconfigure(3, weight=1, uniform="f")
            return g

        def field(g, r, label, w, label2=None, w2=None):
            """One form row; returns its widgets (so a row can be hidden). Without label2/w2 the field spans."""
            items = [ttk.Label(g, text=label, style="Field.TLabel"), w]
            items[0].grid(row=r, column=0, sticky="w", pady=4, padx=(0, 12))
            if w2 is None:
                w.grid(row=r, column=1, columnspan=3, sticky="ew", pady=4)
            else:
                l2 = ttk.Label(g, text=label2, style="Field.TLabel")
                w.grid(row=r, column=1, sticky="ew", pady=4)
                l2.grid(row=r, column=2, sticky="e", pady=4, padx=(10, 8))
                w2.grid(row=r, column=3, sticky="ew", pady=4)
                items += [l2, w2]
            return items

        # --- output ---
        sec("OUTPUT")
        ttk.Checkbutton(b, text="Use this design when cutting", variable=self.enabled,
                        style="Panel.TCheckbutton").pack(anchor="w", pady=(0, 8))
        g = grid(b)
        field(g, 0, "Canvas", ttk.Combobox(g, textvariable=self.canvas_var, values=list(CANVASES), state="readonly"))
        field(g, 1, "Video fit", ttk.Combobox(g, textvariable=self.vfit, values=VIDEO_FITS, state="readonly"))
        field(g, 2, "Background", ttk.Entry(g, textvariable=self.bgc))

        # --- clips page (e.g. Part_01.mp4, Part_02.mp4 cut in the Cut tab): drag them onto the timeline ---
        b = pages["clips"]
        sec("LIBRARY")
        row = ttk.Frame(b, style="Panel.TFrame"); row.pack(fill="x")
        ttk.Button(row, text="+ Add clips…", style="Chip.TButton", command=self.add_clips).pack(
            side="left", fill="x", expand=True)
        ttk.Button(row, text="Remove", style="Chip.TButton", command=self.remove_clip).pack(side="left", padx=(6, 0))
        self.clip_list = tk.Listbox(b, height=12, bg=PANEL2, fg=TEXT, selectbackground=ACCENT,
                                    selectforeground="white", highlightthickness=1, highlightbackground=BORDER,
                                    highlightcolor=ACCENT, relief="flat", activestyle="none", borderwidth=0,
                                    exportselection=False, font=(FONT, 9))
        self.clip_list.pack(fill="x", pady=(10, 0))
        self.clip_list.bind("<ButtonPress-1>", self._bin_press)
        self.clip_list.bind("<B1-Motion>", self._bin_motion)
        self.clip_list.bind("<ButtonRelease-1>", self._bin_release)
        self.clip_list.bind("<Double-Button-1>", self._bin_double)
        self.clip_info = ttk.Label(b, text="", style="Muted.TLabel", wraplength=px(self, 300))
        self.clip_info.pack(anchor="w", pady=(8, 0))

        # --- cut parts to export with Save All Parts (ticked = exported) ---
        sec("EXPORT PARTS")
        row = ttk.Frame(b, style="Panel.TFrame"); row.pack(fill="x")
        ttk.Button(row, text="All", style="Chip.TButton", command=lambda: self._tick_parts(True)).pack(side="left")
        ttk.Button(row, text="None", style="Chip.TButton", command=lambda: self._tick_parts(False)).pack(
            side="left", padx=(6, 0))
        self.parts_box = ttk.Frame(b, style="Panel.TFrame")
        self.parts_box.pack(fill="x", pady=(8, 0))
        self.parts_empty = ttk.Label(self.parts_box, text="No cut parts loaded", style="Muted.TLabel")
        self.parts_empty.pack(anchor="w")

        # --- selected layer ---
        b = pages["design"]
        sec("SELECTED")
        self.sel_lbl = ttk.Label(b, text="", style="SelHead.TLabel")
        self.sel_lbl.pack(anchor="w", pady=(0, 8))
        p = grid(b)
        self.props = p                                  # hidden while a clip block is selected
        field(p, 0, "Name", ttk.Entry(p, textvariable=self.l_name))
        self.kind_box = ttk.Frame(p, style="Panel.TFrame")
        self.kind_box.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(6, 6))

        self.text_frame = ttk.Frame(self.kind_box, style="Panel.TFrame")
        ttk.Label(self.text_frame, text="Text", style="Field.TLabel").pack(anchor="w")
        self.l_text = tk.Text(self.text_frame, height=3, wrap="word", bg=PANEL2, fg=TEXT, insertbackground=TEXT,
                              relief="flat", highlightthickness=1, highlightbackground=BORDER,
                              highlightcolor=ACCENT, font=(FONT, 10), padx=8, pady=6)
        self.l_text.pack(fill="x", pady=(4, 0))
        self.l_text.bind("<KeyRelease>", self._layer_changed)

        self.image_frame = ttk.Frame(self.kind_box, style="Panel.TFrame")
        ttk.Label(self.image_frame, text="Image file", style="Field.TLabel").pack(anchor="w")
        r2 = ttk.Frame(self.image_frame, style="Panel.TFrame"); r2.pack(fill="x", pady=(4, 0))
        ttk.Entry(r2, textvariable=self.l_path).pack(side="left", fill="x", expand=True)
        ttk.Button(r2, text="Browse", style="Chip.TButton", command=lambda: self.browse(self.l_path)).pack(side="left", padx=(6, 0))

        self.text_only = [
            field(p, 2, "Colour", ttk.Entry(p, textvariable=self.l_color, width=8),
                  "Font", ttk.Combobox(p, textvariable=self.l_font, values=FONTS, state="readonly", width=10)),
            field(p, 3, "Box", ttk.Combobox(p, textvariable=self.l_box, values=["none", "filled", "outline"],
                                            state="readonly", width=8),
                  "colour", ttk.Entry(p, textvariable=self.l_boxcolor, width=10)),
        ]

        # --- template ---
        sec("TEMPLATE")
        row = ttk.Frame(b, style="Panel.TFrame"); row.pack(fill="x")
        ttk.Button(row, text="💾  Save design…", style="Chip.TButton", command=self.save_design).pack(
            side="left", fill="x", expand=True)
        ttk.Button(row, text="📂  Load…", style="Chip.TButton", command=self.load_design).pack(
            side="left", fill="x", expand=True, padx=(6, 0))
        ttk.Button(b, text="#  Auto part numbers", style="Chip.TButton", command=self.auto_part_numbers).pack(
            fill="x", pady=(6, 0))

        # --- right workspace: monitor on top (gets all spare height), tracks at the bottom ---
        right = ttk.Frame(self, padding=(16, 12, 16, 10)); right.pack(side="left", fill="both", expand=True)
        self.drawer.before = right
        # monitor | tracks split by a draggable divider (drag it down for a bigger preview, up for more rows)
        split = ttk.PanedWindow(right, orient="vertical"); split.pack(fill="both", expand=True)
        monitor = ttk.Frame(split)
        # tracks start compact: ~30px toolbar + 130px timeline ≈ 160px in total
        tracks = tk.Frame(split, bg=BORDER, padx=1, pady=1)               # 1px border around the editor
        split.add(monitor, weight=1)
        split.add(tracks, weight=0)
        bar = ttk.Frame(tracks, style="Panel.TFrame", padding=(12, 7)); bar.pack(fill="x")
        ttk.Label(bar, text="TRACKS", style="Group.TLabel").pack(side="left", padx=(0, 12))
        for item in (("+ Text", lambda: self.add_layer("text")), ("+ Image", lambda: self.add_layer("image")), None,
                     ("Copy", self.copy_layer), ("Delete", self.del_layer), None,
                     ("▲", lambda: self.move(-1)), ("▼", lambda: self.move(1))):
            if item is None:                                               # small divider between groups
                tk.Frame(bar, bg=BORDER, width=1, height=18).pack(side="left", padx=6)
                continue
            ttk.Button(bar, text=item[0], width=max(3, len(item[0]) + 1), style="Tool.TButton",
                       command=item[1]).pack(side="left", padx=(0, 3))
        tbody = tk.Frame(tracks, bg=BG); tbody.pack(fill="both", expand=True)
        self.tl = TrackTimeline(tbody, self, height=162)
        tl_sb = ttk.Scrollbar(tbody, orient="vertical", command=self.tl.yview)
        self.tl.configure(yscrollcommand=tl_sb.set)
        tl_sb.pack(side="right", fill="y")
        self.tl.pack(side="left", fill="both", expand=True)

        # transport (ONE slim row under the monitor): part picker, refresh, scrubber, time readout
        scrub = ttk.Frame(monitor); scrub.pack(side="bottom", fill="x", pady=(8, 6))
        ttk.Label(scrub, text="Show", style="Bar.TLabel").pack(side="left")
        self.pv_combo = ttk.Combobox(scrub, textvariable=self.pv_part, state="readonly", width=22)
        self.pv_combo.pack(side="left", padx=(6, 4))
        self.pv_combo.bind("<<ComboboxSelected>>", self._pv_part_changed)
        ttk.Button(scrub, text="⟳", width=3, style="Tool.TButton",
                   command=lambda: self.schedule_preview(0)).pack(side="left")
        self.time_lbl = ttk.Label(scrub, text="0:00 / 0:00", style="Time.TLabel", width=11, anchor="e")
        self.time_lbl.pack(side="right")
        self.scale = ttk.Scale(scrub, from_=0, to=60, variable=self.time_var, command=self._scrub_cmd)
        self.scale.pack(side="left", fill="x", expand=True, padx=(14, 10))

        # the monitor: takes ALL remaining height; status + hints float inside its corners
        self.pv_area = tk.Frame(monitor, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        self.pv_area.pack(fill="both", expand=True)
        self.pv_area.pack_propagate(False)
        self.pv_area.bind("<Configure>", self._area_resized)
        self.pv = tk.Canvas(self.pv_area, bg=PANEL, highlightthickness=0, width=300, height=300, takefocus=1)
        self.pv.pack(expand=True)
        self.pv.create_text(150, 150, text="Preview", fill=MUTED, tags="msg")
        corner = dict(bg=PANEL, fg=MUTED, font=(FONT, 9))
        self.canvas_lbl = tk.Label(self.pv_area, text="", **corner)
        self.canvas_lbl.place(x=10, y=8)
        self.pv_status = tk.Label(self.pv_area, text="", wraplength=px(self, 420), justify="right", **corner)
        self.pv_status.place(relx=1.0, x=-10, y=8, anchor="ne")
        self.pv.bind("<Button-1>", self._pv_down)
        self.pv.bind("<B1-Motion>", self._pv_move)
        self.pv.bind("<ButtonRelease-1>", self._pv_up)
        self.pv.bind("<Motion>", self._pv_hover)
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            self.pv.bind(f"<{key}>", lambda e, dx=dx, dy=dy: self._nudge(dx, dy, e))

    # ================= time / parts / clip timeline =================
    # self.clips = the clip list ("bin"); self.seq = clips placed on the timeline (drag from the list, or
    # double-click). With placed clips the timeline is ONE programme: its length is the sum of the clips (not the
    # Cut tab parts), the preview / Save play them in this order, {part} = 1 and {total} = 1.
    # Without placed clips but with cut PARTS in the list (Cut -> Add Design, or files named Part_03.mp4) the
    # picker lists those parts: each previews / exports with its REAL {part} / {part02} / {total}.
    # Otherwise the picker lists the Cut tab parts of the loaded film as before.
    def _idx(self):
        return max(0, self.pv_combo.current())

    @staticmethod
    def _key(path):
        return os.path.normcase(os.path.abspath(path))

    def loaded_parts(self):
        """[PartClip] of the list entries that are cut parts, in part order."""
        out = []
        for p, i in self.clips:
            pc = self.part_of.get(self._key(p))
            if pc:
                out.append(replace(pc, path=p, duration=i.duration))
        return sorted(out, key=lambda c: (c.index, natural_key(c.path)))

    def mode(self):
        """What the Design tab shows and saves:
        "film"     - the Cut tab film's parts, still to be cut (Cut tab -> Add Design before cutting; Cut & Save),
        "timeline" - clips placed on the Clips row (one programme),
        "parts"    - cut part files in the list (after a cut, or files named Part_03.mp4)."""
        if self.film_first and self.app.parts:
            return "film"
        if self.seq:
            return "timeline"
        return "parts" if self.loaded_parts() else "film"

    def show_film_parts(self):
        """Cut tab -> Add Design before cutting: preview / design the film's own parts (nothing to upload)."""
        self.film_first = True
        self._refresh_choices(select=0)
        self._pv_part_changed()

    def active_part(self):
        """The PartClip shown in parts mode, or None (timeline / Cut tab film)."""
        if self.mode() != "parts":
            return None
        parts = self.loaded_parts()
        return parts[min(self._idx(), len(parts) - 1)] if parts else None

    def label_index(self):
        """0-based number for {part} / {part02} of what is shown."""
        if self.mode() == "timeline":
            return 0
        pc = self.active_part()
        return pc.index if pc else self._idx()

    def label_total(self):
        pc = self.active_part()
        return pc.total if pc else self.part_count()

    def part_count(self):
        m = self.mode()
        if m == "timeline":
            return 1
        return len(self.loaded_parts()) if m == "parts" else max(1, len(self.app.parts))

    def seq_layout(self):
        """timeline.Layout of the placed clips (None = nothing placed / not in timeline mode)."""
        return join_clips(self.seq) if self.mode() == "timeline" else None

    def _info_of(self, path):
        k = self._key(path)
        return next((i for p, i in self.clips if self._key(p) == k), None)

    def source_info(self):
        """Size of the picture that enters the design: the joined timeline size, a cut part, or the Cut tab film."""
        lay = self.seq_layout()
        if lay:
            return VideoInfo(lay.duration, lay.size[0], lay.size[1], lay.fps)
        pc = self.active_part()
        if pc:
            return self._info_of(pc.path)
        return getattr(self.app, "main_info", None)

    def video_label(self):
        m = self.mode()
        if m == "timeline":
            return f"Timeline  ·  {len(self.seq)} clip{'s' if len(self.seq) != 1 else ''}"
        return f"Part {self.label_index() + 1:02d}" if m == "parts" else f"Part {self._idx() + 1}"

    def seq_names(self):
        return [Path(it.path).name for it in self.seq]

    def part_duration(self):
        if self.mode() == "timeline":
            return max(0.1, sequence_duration(self.seq))
        pc = self.active_part()
        if pc:
            return max(0.1, pc.duration)
        parts, i = self.app.parts, self._idx()
        return (parts[i][1] - parts[i][0]) if parts and i < len(parts) else 60.0

    def part_start(self):
        if self.mode() != "film":
            return 0.0
        parts, i = self.app.parts, self._idx()
        return parts[i][0] if parts and i < len(parts) else 0.0

    def _choices(self):
        m = self.mode()
        if m == "timeline":
            return [f"Timeline  ·  {mmss(self.part_duration())}"]
        if m == "parts":
            return [f"Part {c.index + 1:02d} / {c.total}  ·  {Path(c.path).name}" for c in self.loaded_parts()]
        n = self.part_count()
        return [f"Part {i + 1:02d} / {n}  ·  film" for i in range(n)] if self.app.parts else ["Part 1"]

    def _refresh_choices(self, select=None):
        """Fill the Show picker + clip list; select = index to show (None = keep the current one)."""
        vals = self._choices()
        k = self._idx() if select is None else select
        k = min(max(0, k), len(vals) - 1)
        self.pv_combo.config(values=vals)
        self.pv_part.set(vals[k])
        keep = self.clip_list.curselection()
        self.clip_list.delete(0, "end")
        for p, i in self.clips:
            self.clip_list.insert("end", f"{Path(p).name}   {fmt(i.duration)}  ·  {i.width}×{i.height}")
        if keep and keep[0] < len(self.clips):
            self.clip_list.selection_set(keep[0])
        n = len(self.seq)
        self.clip_info.config(text=f"On timeline: {n} clip{'s' if n != 1 else ''}  ·  {mmss(self.part_duration())}"
                              if n else "")
        self._rebuild_export_list()
        if hasattr(self.app, "btn_saveall"):
            self.app.update_footer()

    def _probe_into_list(self, paths):
        """Probe and append new files to the clip list. Returns the paths that were added."""
        app = self.app
        have = {self._key(p) for p, _ in self.clips}
        added, bad = [], []
        self.pv_status.config(text="Reading clips…"); self.update_idletasks()
        for p in paths:
            if self._key(p) in have:
                added.append(p); continue                      # already listed: still counts (e.g. a re-cut)
            try:
                info = probe(app.ffprobe, p)
            except Exception:
                bad.append(f"{Path(p).name}: not a readable video"); continue
            if info.duration <= 0.1:
                bad.append(f"{Path(p).name}: too short"); continue
            self.clips.append((p, info)); have.add(self._key(p)); added.append(p)
        self.pv_status.config(text="")
        if bad:
            messagebox.showwarning("Some clips skipped", "\n".join(bad[:12]))
        return added

    def add_clips(self):
        if not self.app.ffprobe:
            return self.app.warn_ffmpeg()
        paths = filedialog.askopenfilenames(title="Add clips (e.g. Part_01.mp4, Part_02.mp4)", filetypes=VIDEO_TYPES)
        if not paths:
            return
        self._probe_into_list(sorted(paths, key=natural_key))
        self._number_named_parts()
        self.film_first = False
        self._refresh_choices(select=0)
        self._pv_part_changed()

    def _number_named_parts(self):
        """Clips named like Part_03.mp4 (added by hand) become parts; {total} = the highest number / their count.
        Parts that came from the Cut tab keep their exact numbers."""
        named = []
        for p, i in self.clips:
            k = self._key(p)
            if k in self.part_of and k not in self._named:
                continue
            n = part_number_from_name(p)
            if n:
                named.append((k, p, i, n))
        total = max([n for *_, n in named] + [len(named)]) if named else 0
        for k, p, i, n in named:
            srt = str(Path(p).with_suffix(".srt"))
            self.part_of[k] = PartClip(p, i.duration, n - 1, total, srt if os.path.isfile(srt) else "")
            self._named.add(k)

    def load_parts(self, parts):
        """Cut -> Add Design: the exported parts (PartClip, real numbers) become the clip list, in part order;
        the clip timeline is cleared so the Show picker steps through Part 01, Part 02, ..."""
        if not self.app.ffprobe:
            return self.app.warn_ffmpeg()
        parts = sorted([c for c in parts if os.path.isfile(c.path)], key=lambda c: c.index)
        added = {self._key(p) for p in self._probe_into_list([c.path for c in parts])}
        for c in parts:
            k = self._key(c.path)
            if k in added:
                self.part_of[k] = c
                self._named.discard(k)
        self.seq, self.seq_sel, self.film_first = [], None, False
        first = next((k for k, c in enumerate(self.loaded_parts())
                      if parts and self._key(c.path) == self._key(parts[0].path)), 0)
        self._refresh_choices(select=first)
        self._pv_part_changed()
        return len(added)

    # ---- Save All Parts selection ----
    def _rebuild_export_list(self):
        for w in self.parts_box.winfo_children():
            if w is not self.parts_empty:
                w.destroy()
        if self.mode() == "film" and self.app.parts:          # film parts = the Cut tab selection (Cut & Save)
            self.parts_empty.pack_forget()
            for i in range(len(self.app.parts)):
                v = tk.BooleanVar(value=i in self.app.selected)
                v.trace_add("write", lambda *_, i=i, v=v: self._film_tick(i, v.get()))
                ttk.Checkbutton(self.parts_box, text=f"Part {i + 1:02d}  ·  film", variable=v,
                                style="Panel.TCheckbutton").pack(anchor="w", pady=1)
                self._film_vars[i] = v
            return
        self._film_vars = {}
        parts = self.loaded_parts() if self.mode() == "parts" else []
        keys = [self._key(c.path) for c in parts]
        self.export_vars = {k: self.export_vars.get(k) or tk.BooleanVar(value=True) for k in keys}
        if not parts:
            self.parts_empty.pack(anchor="w"); return
        self.parts_empty.pack_forget()
        for c, k in zip(parts, keys):
            ttk.Checkbutton(self.parts_box, text=f"Part {c.index + 1:02d}  ·  {Path(c.path).name}",
                            variable=self.export_vars[k], style="Panel.TCheckbutton").pack(anchor="w", pady=1)

    def _film_tick(self, i, on):
        sel = set(self.app.selected)
        sel = sel | {i} if on else sel - {i}
        if sel != self.app.selected:
            self.app.selected = sel
            self.app.sync()

    def sync_film_ticks(self):
        """The Cut tab selection changed (All / None / clicks): mirror it on the film checkboxes."""
        for i, v in self._film_vars.items():
            if v.get() != (i in self.app.selected):
                v.set(i in self.app.selected)

    def _tick_parts(self, on):
        if self.mode() == "film" and self.app.parts:
            self.app.selected = set(range(len(self.app.parts))) if on else set()
            self.app.sync()
            return
        for v in self.export_vars.values():
            v.set(on)

    def batch_selection(self):
        """[PartClip] ticked for Save All Parts, in part order."""
        return [c for c in self.loaded_parts() if self.export_vars.get(self._key(c.path), tk.BooleanVar()).get()]

    def remove_clip(self):
        """Remove the selected clip from the list (and every block of it on the timeline)."""
        sel = self.clip_list.curselection()
        if not sel:
            return
        path = self.clips.pop(sel[0])[0]
        k = self._key(path)
        self.part_of.pop(k, None); self._named.discard(k); self.export_vars.pop(k, None)
        self.seq = [it for it in self.seq if it.path != path]
        if self.seq_sel is not None:
            self.seq_sel = None
            self.reload_layers()
        self.seq_changed()

    # ---- the Clips row of the timeline ----
    def place_clip(self, k, index=None):
        """Put clip k of the list on the timeline at position index (None = at the end)."""
        if not 0 <= k < len(self.clips):
            return
        p, i = self.clips[k]
        item = MediaItem(p, i.duration, i.has_audio, width=i.width, height=i.height, fps=i.fps)
        index = len(self.seq) if index is None else index
        self.seq = insert_item(self.seq, item, index)
        self.seq_sel = min(index, len(self.seq) - 1)
        self.film_first = False                          # a placed clip switches to the clip timeline
        self.seq_changed()

    def move_seq(self, src, dst):
        """Reorder: the block at src goes before / after the others (dst = index after removing it)."""
        if src == dst or not 0 <= src < len(self.seq):
            return
        self.seq = move_item(self.seq, src, dst)
        self.seq_sel = max(0, min(dst, len(self.seq) - 1))
        self.seq_changed()

    def select_seq(self, k):
        self.seq_sel = k
        self.video_on = False
        self.sel_lbl.config(text=f"\u25a4  {self.seq_names()[k]}  \u00b7  clip {k + 1} of {len(self.seq)}")
        self.props.pack_forget()                        # the layer fields do not belong to a clip
        self.tl.redraw()

    def remove_seq(self, k):
        if 0 <= k < len(self.seq):
            self.seq.pop(k)
            self.seq_sel = None
            self.seq_changed()
            self.reload_layers()                         # back to the layer that was selected

    def seq_changed(self):
        """The placed clips changed: new length / order -> picker, scrubber, tracks and preview."""
        self._refresh_choices(select=0)
        self._pv_part_changed()

    def _bin_press(self, e):
        k = self.clip_list.nearest(e.y)
        inside = self.clips and 0 <= k < len(self.clips) and e.y <= self.clip_list.bbox(k)[1] + 30
        self._bin_drag = dict(k=k, x=e.x_root, y=e.y_root, on=False) if inside else None

    def _bin_motion(self, e):
        d = self._bin_drag
        if not d:
            return
        if not d["on"] and abs(e.x_root - d["x"]) + abs(e.y_root - d["y"]) > 8:
            d["on"] = True
            self.clip_list.config(cursor="hand2")
        if d["on"]:
            self.tl.drop_hover(e.x_root, e.y_root)

    def _bin_release(self, e):
        d, self._bin_drag = self._bin_drag, None
        self.clip_list.config(cursor="")
        if not d or not d["on"]:
            return
        index = self.tl.drop_hover(e.x_root, e.y_root)
        self.tl.drop_hover(None, None)
        if index is not None:
            self.place_clip(d["k"], index)

    def _bin_double(self, e):
        k = self.clip_list.nearest(e.y)
        if self.clips and 0 <= k < len(self.clips):
            self.place_clip(k)

    def set_time(self, t, quick=False, from_scale=False):
        T = self.part_duration()
        self.cur_time, self._time_init = max(0.0, min(float(t), T)), True
        if not from_scale:
            self._loading = True; self.time_var.set(self.cur_time); self._loading = False
        self._show_time()
        self.tl.redraw(); self.draw_overlay()
        self.schedule_preview(250 if quick else 400)

    def _show_time(self):
        self.time_lbl.config(text=f"{mmss(self.cur_time)} / {mmss(self.part_duration())}")

    def _scrub_cmd(self, v):
        if not self._loading:
            self.set_time(float(v), from_scale=True)

    def _pv_part_changed(self, _e=None):
        T = self.part_duration()
        self.scale.config(to=T)
        self.set_time(min(self.cur_time or 0, T))

    def on_show(self):
        self._refresh_choices()
        T = self.part_duration()
        self.scale.config(to=T)
        if not self._time_init or self.cur_time > T:
            self.cur_time, self._time_init = min(10.0, T / 2), True
        self._loading = True; self.time_var.set(self.cur_time); self._loading = False
        self._show_time()
        self._load_settings()
        self.reload_layers()
        self.schedule_preview(100)

    # ================= design <-> widgets =================
    def _load_settings(self):
        d = self.design
        self._loading = True
        self.enabled.set(d.enabled); self.canvas_var.set(d.canvas)
        self.bgc.set(d.bg); self.vfit.set(d.video_fit)
        self._loading = False
        self._show_canvas()

    def _show_canvas(self):
        W, H = CANVASES[self.design.canvas]
        self.canvas_lbl.config(text=f"{self.design.canvas.split()[0]}  ·  {W}×{H}")

    def _settings_changed(self, *_):
        if self._loading:
            return
        d = self.design
        d.enabled = self.enabled.get()
        d.canvas = self.canvas_var.get() or d.canvas
        d.video_fit = self.vfit.get() if self.vfit.get() in VIDEO_FITS else "fill"
        d.bg = self.bgc.get().strip() or "black"
        self._show_canvas()
        self._calc_max_dim()
        self.tl.redraw()
        self.draw_overlay()
        self.schedule_preview()

    def reload_layers(self, select=None):
        layers = self.design.layers
        if select is not None:                # an explicit layer (new / copied) takes over from the video
            self.video_on = False
        select = select if select is not None else self.sel
        lay = next((l for l in layers if l.id == select), layers[0] if layers else None)
        if lay is None:
            self.sel = None
            self.sel_lbl.config(text="No layer  ·  add one with + Text / + Image")
            self.tl.redraw()
            return
        self._select_layer(lay.id)

    def select_layer_id(self, lid):
        self.video_on, self.seq_sel = False, None
        self._select_layer(lid)

    def select_video(self):
        """The video box becomes the target (click it in the preview or the Video row in the tracks)."""
        self.video_on, self.seq_sel = True, None
        self._show_props()
        self.sel_lbl.config(text="\u25b6  Video")
        self.tl.redraw()
        self.draw_overlay()

    def _show_props(self):
        if not self.props.winfo_manager():
            self.props.pack(fill="x", after=self.sel_lbl)

    def _target(self, lid):
        return self.vtarget if lid == "video" else self.design.layer(lid)

    def _select_layer(self, lid):
        l = self.design.layer(lid)
        if not l:
            return
        self.sel = lid
        self._show_props()
        self._loading = True
        self.l_name.set(l.name); self.l_path.set(l.path)
        self.l_color.set(l.color); self.l_font.set(l.font); self.l_box.set(l.box); self.l_boxcolor.set(l.box_color)
        self.l_text.delete("1.0", "end"); self.l_text.insert("1.0", l.text)
        self._loading = False
        is_text = l.kind == "text"
        self.text_frame.pack_forget(); self.image_frame.pack_forget()
        (self.text_frame if is_text else self.image_frame).pack(fill="x")
        self.sel_lbl.config(text=f"{'T' if is_text else '▣'}  {l.name}  ·  {'text' if is_text else 'image'} layer")
        for row in self.text_only:
            for w in row:
                w.grid() if is_text else w.grid_remove()
        self.tl.redraw()
        self.draw_overlay()

    def times_changed(self, layer):
        """Called by the timeline while a bar is dragged (the bar already changed layer.start / end)."""
        end = f"{layer.end:g}s" if layer.end > layer.start else "end"
        self.pv_status.config(text=f"{layer.name}:  {layer.start:g}s \u2192 {end}")
        self.tl.redraw()
        self.draw_overlay()

    def _layer_changed(self, *_):
        if self._loading or self.sel is None:
            return
        l = self.design.layer(self.sel)
        if not l:
            return
        l.name = self.l_name.get() or l.name
        self.sel_lbl.config(text=f"{'T' if l.kind == 'text' else '▣'}  {l.name}  ·  {l.kind} layer")
        if l.kind == "text":
            l.text = self.l_text.get("1.0", "end-1c")
        else:
            l.path = self.l_path.get().strip()
        l.color, l.font = self.l_color.get().strip() or "white", self.l_font.get() or l.font
        l.box, l.box_color = self.l_box.get() or "none", self.l_boxcolor.get().strip() or "black@0.6"
        self.tl.redraw()
        self.draw_overlay()
        self.schedule_preview()

    # ================= layer actions =================
    def add_layer(self, kind):
        d = self.design
        if kind == "text":
            l = Layer(d.new_id(), "text", "Text", text="New text", x=50, y=50, size=40)
        else:
            l = Layer(d.new_id(), "image", "Image", x=50, y=50, size=20)
        d.layers.append(l)
        self.reload_layers(l.id)
        if kind == "image":
            self.browse(self.l_path)
        self.schedule_preview()

    def copy_layer(self):
        if self.video_on:
            return
        l = self.design.layer(self.sel)
        if not l:
            return
        c = replace(l, id=self.design.new_id(), name=l.name + " copy", x=min(100, l.x + 3), y=min(100, l.y + 3))
        self.design.layers.append(c)
        self.reload_layers(c.id)
        self.schedule_preview()

    def del_layer(self):
        if self.seq_sel is not None:                     # a block in the Clips row is selected
            return self.remove_seq(self.seq_sel)
        if self.video_on:
            return
        if self.sel is None:
            return
        d = self.design
        d.layers = [l for l in d.layers if l.id != self.sel]
        for k in [k for k in d.overrides if k.startswith(f"{self.sel}:")]:
            d.overrides.pop(k)
        self.sel = None
        self.reload_layers()
        self.draw_overlay()
        self.schedule_preview()

    def move(self, delta):
        if self.video_on:
            return
        L = self.design.layers
        i = next((i for i, l in enumerate(L) if l.id == self.sel), None)
        if i is None or not (0 <= i + delta < len(L)):
            return
        L[i], L[i + delta] = L[i + delta], L[i]
        self.tl.redraw()
        self.schedule_preview()

    def browse(self, var):
        p = filedialog.askopenfilename(filetypes=IMG_TYPES)
        if p:
            var.set(p)

    # ================= template =================
    def save_design(self):
        p = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("Design", "*.json")],
                                         initialfile="my_design.json")
        if p:
            with open(p, "w", encoding="utf-8") as f:
                f.write(self.design.to_json())

    def load_design(self):
        p = filedialog.askopenfilename(filetypes=[("Design", "*.json")])
        if not p:
            return
        try:
            with open(p, encoding="utf-8") as f:
                d = Design.from_json(f.read())
        except Exception as e:
            messagebox.showerror("Cannot load design", str(e)); return
        n = normalize_part_labels(d, 0, self.label_total())  # a template made on Part 1: "Part 1" -> "Part {part}"
        self.app.design = d
        self.sel = None
        self._load_settings()
        self.reload_layers()
        self.schedule_preview(100)
        self.pv_status.config(text=f"Template loaded  ·  {n} label{'s' if n != 1 else ''} now auto-numbered"
                              if n else "Template loaded")

    def auto_part_numbers(self):
        """Typed 'Part 3' / 'Episode 03' while Part 3 is shown -> {part} / {part02} (and 'of N' -> {total})."""
        n = normalize_part_labels(self.design, self.label_index(), self.label_total())
        self.reload_layers()
        self.schedule_preview(0)
        self.pv_status.config(text=f"{n} label{'s' if n != 1 else ''} auto-numbered" if n
                              else f"No 'Part {self.label_index() + 1}' labels found")

    # ================= preview rendering =================
    def _calc_max_dim(self):
        W, H = CANVASES[self.design.canvas]
        w, h = self._area
        fit = min((w - 12) / W, (h - 48) / H)    # largest scale that fits (24px top/bottom kept for the corner labels)
        md = int(max(240, min(1600, max(W, H) * fit)))
        if abs(md - self.max_dim) >= 24:
            self.max_dim = md
            return True
        return False

    def _area_resized(self, e):
        self._area = (e.width, e.height)
        if self._calc_max_dim():
            self.schedule_preview(500)

    def schedule_preview(self, delay=700):
        if self._pv_job:
            self.after_cancel(self._pv_job)
        self._pv_job = self.after(delay, self.refresh_preview)

    def refresh_preview(self):
        self._pv_job = None
        app = self.app
        if self._pv_busy:
            self._pv_again = True; return
        if not app.ffmpeg:
            self.pv_status.config(text="ffmpeg not found - preview unavailable."); return
        idx = min(self._idx(), self.part_count() - 1)
        label, total = self.label_index(), self.label_total()  # what {part} / {total} show (same as the export)
        rel = self.cur_time or 0.0
        at = 0.0
        self._pv_n += 1
        out = os.path.join(self._tmp, f"pv{self._pv_n}.png")
        design, video, ffmpeg, md = copy.deepcopy(self.design), app.video, app.ffmpeg, self.max_dim
        fit = None
        lay = self.seq_layout()
        pc = self.active_part()
        if lay:                                           # the clip timeline: same order / size as the export
            src, at = lay.source_at(min(rel, max(0.0, lay.duration - 0.1)))
            video, at = src.path, min(at, max(0.0, src.end - 0.1))
            fit = lay.size if not lay.simple else None
        elif pc:                                          # a loaded cut part: plain file time
            video, at = pc.path, min(rel, max(0.0, pc.duration - 0.1))
        elif app.parts:
            s, e = app.parts[idx]
            at = min(s + rel, e - 0.1)
            if getattr(app, "layout", None) is not None:
                src, at = app.layout.source_at(at)        # same frame the export will use
                video = src.path
        self._pv_W = CANVASES[design.canvas][0]
        self._pv_busy = True
        self.pv_status.config(text="Rendering preview…")

        def work():
            try:
                render_preview(ffmpeg, video, at, design, label, total, out, md, rel_t=rel, fit=fit)
                err = None
            except Exception as ex:
                err = str(ex)
            self.after(0, lambda: self._pv_done(out, err))

        threading.Thread(target=work, daemon=True).start()

    def _pv_done(self, out, err):
        self._pv_busy = False
        if err:
            self.pv_status.config(text="Preview error: " + (err.strip().splitlines() or ["?"])[-1][:160])
        else:
            try:
                img = tk.PhotoImage(file=out)
                self._pv_img = img
                self.pv_scale = img.width() / self._pv_W
                self.pv.delete("img", "msg")
                self.pv.config(width=img.width(), height=img.height())
                self.pv.create_image(0, 0, anchor="nw", image=img, tags="img")
                self.pv.tag_lower("img")
                self.pv_status.config(text="")
                os.remove(out)
                self.draw_overlay()
            except Exception as ex:
                self.pv_status.config(text=f"Cannot show preview: {ex}")
        if self._pv_again:
            self._pv_again = False
            self.schedule_preview(200)

    # ================= boxes, overlay, mouse =================
    def _font(self, name, px):
        key = (name, px)
        if key not in self._fonts:
            bold = name.endswith(" Bold")
            fam = name[:-5] if bold else name
            self._fonts[key] = tkfont.Font(family=fam, size=-px, weight="bold" if bold else "normal")
        return self._fonts[key]

    def _video_geom(self):
        i = self.source_info()
        sw, sh = (i.width, i.height) if i else (1280, 720)       # 1280x720 = the grey dummy without a video
        b = video_box(self.design, sw, sh)
        return b, b[2], b[3]

    def _geom(self, l):
        """((left, top, w, h) in output pixels, ref_w, ref_h) or None if the layer is not visible now."""
        if l.kind == "video":
            return self._video_geom()
        d = self.design
        W, H = CANVASES[d.canvas]
        k = W / 1080
        val = resolve(d, l, self.label_index(), self.label_total())
        if not val or not val.strip() or not active_at(l, self.cur_time or 0.0):
            return None
        if l.kind == "image":
            if not os.path.isfile(val):
                return None
            sz = image_size(self.app.ffprobe, val) or (1, 1)
            w = W * l.size / 100
            h = H * l.height / 100 if l.height > 0 else w * sz[1] / sz[0]
            return ((W - w) * l.x / 100, (H - h) * l.y / 100, w, h), w, h
        fs = max(8, int(l.size * k))
        lh = int(fs * 1.4)
        f = self._font(l.font, fs)
        th = f.metrics("linespace")
        lines = [(i, t) for i, t in enumerate(val.split("\n")) if t.strip()]
        if not lines:
            return None
        ws = [f.measure(t) for _, t in lines]
        top0 = (H - th) * l.y / 100
        left = min((W - w) * l.x / 100 for w in ws)
        right = max((W - w) * l.x / 100 + w for w in ws)
        top = top0 + lines[0][0] * lh
        bottom = top0 + lines[-1][0] * lh + th
        pad = int(14 * k) if l.box != "none" else 2
        return (left - pad, top - pad, right - left + 2 * pad, bottom - top + 2 * pad), max(ws), th

    def draw_overlay(self):
        c = self.pv
        c.delete("ov")
        if self._pv_img is None:
            return
        sc = self.pv_scale
        items = ([self.vtarget] if self.video_on else []) + list(self.design.layers)
        for l in items:
            g = self._geom(l)
            if not g:
                continue
            b = self._ghost if (self._ghost and self._pdrag and l.id == self._pdrag["lid"]) else g[0]
            x0, y0 = b[0] * sc, b[1] * sc
            x1, y1 = x0 + b[2] * sc, y0 + b[3] * sc
            if (l.kind == "video") or (l.id == self.sel and not self.video_on):
                c.create_rectangle(x0, y0, x1, y1, outline=ACCENT_HOVER, width=2, tags="ov")
                for hx, hy in self._handles(l, (x0, y0, x1, y1)).values():
                    c.create_rectangle(hx - 5, hy - 5, hx + 5, hy + 5, fill=ACCENT_HOVER, outline="white", tags="ov")
                ty = y0 - 18 if y0 >= 18 else y1 + 2
                t = c.create_text(x0 + 6, ty + 8, text=l.name, anchor="w", fill="white",
                                  font=(FONT, 8, "bold"), tags="ov")
                bx = c.bbox(t)
                c.tag_lower(c.create_rectangle(x0, ty, bx[2] + 6, ty + 16, fill=ACCENT_HOVER, outline="",
                                               tags="ov"), t)
            else:
                c.create_rectangle(x0, y0, x1, y1, outline="#7c7c8a", dash=(3, 3), tags="ov")
        if self._pdrag and any(self._guides):
            W, H = CANVASES[self.design.canvas]
            if self._guides[0]:
                c.create_line(W / 2 * sc, 0, W / 2 * sc, H * sc, fill=GUIDE, dash=(6, 4), tags="ov")
            if self._guides[1]:
                c.create_line(0, H / 2 * sc, W * sc, H / 2 * sc, fill=GUIDE, dash=(6, 4), tags="ov")

    @staticmethod
    def _handles(l, r):
        """{handle: (x, y)} for a box r = (x0, y0, x1, y1) in preview pixels.
        Text only has corners (its size is the font size); images and the video also get edge handles."""
        x0, y0, x1, y1 = r
        xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
        pts = {"nw": (x0, y0), "n": (xm, y0), "ne": (x1, y0), "e": (x1, ym),
               "se": (x1, y1), "s": (xm, y1), "sw": (x0, y1), "w": (x0, ym)}
        names = CORNERS if l.kind == "text" else HANDLES
        return {k: pts[k] for k in names}

    def _hit(self, e):
        """('resize'|'move', layer, geom, handle) for the thing under the mouse, else None."""
        sc = self.pv_scale
        sel = self.vtarget if self.video_on else (self.design.layer(self.sel) if self.sel is not None else None)
        if sel:
            g = self._geom(sel)
            if g:
                b = g[0]
                r = (b[0] * sc, b[1] * sc, (b[0] + b[2]) * sc, (b[1] + b[3]) * sc)
                for name, (hx, hy) in self._handles(sel, r).items():
                    if abs(e.x - hx) <= 8 and abs(e.y - hy) <= 8:
                        return "resize", sel, g, name
        ox, oy = e.x / sc, e.y / sc
        for l in reversed(self.design.layers):
            g = self._geom(l)
            if g:
                b = g[0]
                if b[0] <= ox <= b[0] + b[2] and b[1] <= oy <= b[1] + b[3]:
                    return "move", l, g, None
        g = self._video_geom()
        b = g[0]
        if b[0] <= ox <= b[0] + b[2] and b[1] <= oy <= b[1] + b[3]:
            return "move", self.vtarget, g, None
        return None

    def _pv_hover(self, e):
        if self._pv_img is None or self._pdrag:
            return
        h = self._hit(e)
        self.pv.config(cursor=HANDLE_CURSOR[h[3]] if h and h[0] == "resize" else ("fleur" if h else ""))

    def _pv_down(self, e):
        self.pv.focus_set()
        if self._pv_img is None:
            return
        h = self._hit(e)
        if not h:
            return
        mode, l, g, handle = h
        if self._pv_job:                                  # no re-render in the middle of a drag (avoids jumps)
            self.after_cancel(self._pv_job); self._pv_job = None
        if l.kind == "video":
            if not self.video_on:
                self.select_video()
        elif l.id != self.sel or self.video_on:
            self.select_layer_id(l.id)
        W, H = CANVASES[self.design.canvas]
        self._pdrag = dict(mode=mode, handle=handle, lid=l.id, x0=e.x, y0=e.y, box=g[0], wr=g[1], hr=g[2],
                           X=l.x, Y=l.y, size=l.size, W=W, H=H, height=getattr(l, "height", 0.0),
                           vw=getattr(l, "w", 0.0), vh=getattr(l, "h", 0.0))
        self._ghost = g[0]

    def _pv_move(self, e):
        d = self._pdrag
        if not d:
            return
        l = self._target(d["lid"])
        if not l:
            return
        sc = self.pv_scale
        dx, dy = (e.x - d["x0"]) / sc, (e.y - d["y0"]) / sc
        W, H, wr, hr = d["W"], d["H"], d["wr"], d["hr"]
        bl, bt, bw, bh = d["box"]
        if d["mode"] == "move":
            denx, deny = W - wr, H - hr
            l.x = min(100.0, max(0.0, d["X"] + (dx / denx * 100 if denx > 1 else 0)))
            l.y = min(100.0, max(0.0, d["Y"] + (dy / deny * 100 if deny > 1 else 0)))
            gx = gy = False
            if not (getattr(e, "state", 0) & 1):                         # Shift held = no snapping
                l.x, gx = center_snap(bl, bw, W, denx, d["X"], l.x)
                l.y, gy = center_snap(bt, bh, H, deny, d["Y"], l.y)
            self._guides = (gx, gy)
            self._ghost = (bl + (l.x - d["X"]) * denx / 100, bt + (l.y - d["Y"]) * deny / 100, bw, bh)
        else:
            hd = d["handle"]
            fw, fh = self._apply_scale(l, d, *drag_scale(d["box"], hd, dx, dy))
            nwr, nhr = wr * fw, hr * fh
            # the side / corner opposite the handle stays put (a full-width video keeps its % on corner drags)
            corner = hd in CORNERS
            l.x = anchor_pct(W, wr, nwr, d["X"], "w" in hd, corner)
            l.y = anchor_pct(H, hr, nhr, d["Y"], "n" in hd, corner)
            dxl = (W - nwr) * l.x / 100 - (W - wr) * d["X"] / 100     # how far the ref box's left / top moved
            dyt = (H - nhr) * l.y / 100 - (H - hr) * d["Y"] / 100
            self._ghost = (bl + dxl, bt + dyt, bw * fw, bh * fh)
        self.draw_overlay()
        self._readout(l)

    @staticmethod
    def _apply_scale(l, d, fw, fh):
        """Apply width / height factors to the target's size fields (with limits); returns the real factors.
        text: font size (corners only)  ·  image: width % + height % (height stays 'auto' on corner drags)
        video: old auto size % on corner drags, otherwise an explicit W x H box (starts from the current box)."""
        W, H = d["W"], d["H"]
        if l.kind == "text":
            l.size = min(400.0, max(6.0, d["size"] * fw))
            f = l.size / d["size"]
            return f, f
        if l.kind == "image":
            l.size = min(100.0, max(1.0, d["size"] * fw))
            rw = l.size / d["size"]
            if d["height"] <= 0 and abs(fw - fh) < 1e-9:
                return rw, rw
            h0 = d["height"] or max(0.1, d["hr"] / H * 100)
            l.height = min(100.0, max(1.0, h0 * fh))
            return rw, l.height / h0
        if d["vw"] <= 0 and d["vh"] <= 0 and abs(fw - fh) < 1e-9:
            l.size = min(100.0, max(10.0, d["size"] * fw))
            f = l.size / d["size"]
            return f, f
        w0 = d["vw"] or max(0.1, d["wr"] / W * 100)
        h0 = d["vh"] or max(0.1, d["hr"] / H * 100)
        l.w, l.h = min(100.0, max(5.0, w0 * fw)), min(100.0, max(5.0, h0 * fh))
        return l.w / w0, l.h / h0

    def _pv_up(self, _e):
        if not self._pdrag:
            return
        self._pdrag, self._ghost, self._guides = None, None, (False, False)
        self.draw_overlay()
        self.schedule_preview(0)
        self.tl.redraw()

    def _readout(self, l):
        if l.kind == "text":
            size = f"{l.size:.0f}px"
        elif l.kind == "image":
            size = f"W {l.size:.1f}%  H " + (f"{l.height:.1f}%" if l.height > 0 else "auto")
        else:
            size = f"W {l.w:.1f}%  H {l.h:.1f}%" if (l.w > 0 or l.h > 0) else f"{l.size:.1f}%"
        self.pv_status.config(text=f"{l.name}:  X {l.x:.1f}%   Y {l.y:.1f}%   size {size}")

    def _nudge(self, dx, dy, e):
        l = self.vtarget if self.video_on else (self.design.layer(self.sel) if self.sel is not None else None)
        if not l:
            return "break"
        step = 1.0 if (e.state & 1) else 0.2
        l.x = min(100.0, max(0.0, l.x + dx * step))
        l.y = min(100.0, max(0.0, l.y + dy * step))
        self.draw_overlay()
        self._readout(l)
        self.schedule_preview(500)
        return "break"