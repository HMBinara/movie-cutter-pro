import copy, os, sys, tempfile, threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog, messagebox
from dataclasses import replace

from ..config import BG, PANEL, PANEL2, BORDER, MUTED, ACCENT_HOVER
from ..design import CANVASES, FONTS, Layer, Design, render_preview, resolve, active_at, image_size, video_box
from .widgets import ScrollFrame, px
from .tracks import TrackTimeline, mmss

IMG_TYPES = [("Images", "*.png *.jpg *.jpeg *.webp *.bmp"), ("All files", "*.*")]
RESIZE_CURSOR = "size_nw_se" if sys.platform.startswith("win") else "bottom_right_corner"


def fnum(var, default, lo=None, hi=None):
    try:
        v = float(var.get())
    except Exception:
        return default
    if lo is not None: v = max(lo, v)
    if hi is not None: v = min(hi, v)
    return v


class _VideoTarget:
    """Lets the preview drag / resize / nudge code treat the video like a layer:
    x / y / size map to design.video_x / video_y / video_size."""
    id, kind, name = "video", "video", "Video"

    def __init__(self, tab):
        self.tab = tab

    x = property(lambda s: s.tab.design.video_x, lambda s, v: setattr(s.tab.design, "video_x", v))
    y = property(lambda s: s.tab.design.video_y, lambda s, v: setattr(s.tab.design, "video_y", v))
    size = property(lambda s: s.tab.design.video_size, lambda s, v: setattr(s.tab.design, "video_size", v))


class DesignTab(ttk.Frame):
    """Second tab: layers as tracks on a timeline + a preview where items can be dragged and resized."""

    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.sel = None                        # id of the selected layer
        self.video_on = False                  # True = the video itself is the drag / nudge target
        self.vtarget = _VideoTarget(self)
        self.cur_time, self._time_init = 0.0, False    # playhead, seconds inside the previewed part
        self.max_dim, self._area = 520, (400, 520)
        self.pv_scale, self._pv_W = 1.0, 1080
        self._loading = False
        self._pv_job, self._pv_busy, self._pv_again = None, False, False
        self._pv_img, self._pv_n = None, 0
        self._ghost, self._pdrag = None, None
        self._fonts = {}
        self._tmp = tempfile.mkdtemp(prefix="mcp_ui_")

        self.enabled = tk.BooleanVar(value=False)
        self.canvas_var = tk.StringVar()
        self.vsize, self.vpos, self.bgc = tk.StringVar(value="100"), tk.StringVar(value="50"), tk.StringVar(value="black")
        self.vposx = tk.StringVar(value="50")
        self.l_name, self.l_path = tk.StringVar(), tk.StringVar()
        self.l_x, self.l_y, self.l_size = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.l_start, self.l_end = tk.StringVar(), tk.StringVar()
        self.l_color, self.l_font = tk.StringVar(), tk.StringVar()
        self.l_box, self.l_boxcolor = tk.StringVar(), tk.StringVar()
        self.ov_part, self.ov_value, self.pv_part = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.time_var = tk.DoubleVar(value=0.0)

        self._build()
        self._load_settings()
        self.reload_layers()
        for v in (self.enabled, self.canvas_var, self.vsize, self.vpos, self.vposx, self.bgc):
            v.trace_add("write", self._settings_changed)
        for v in (self.l_name, self.l_path, self.l_x, self.l_y, self.l_size, self.l_start, self.l_end,
                  self.l_color, self.l_font, self.l_box, self.l_boxcolor):
            v.trace_add("write", self._layer_changed)

    @property
    def design(self):
        return self.app.design

    # ================= layout =================
    def _build(self):
        left = ScrollFrame(self, bg=PANEL, width=px(self, 380), padding=(18, 4, 18, 18))
        left.pack(side="left", fill="y")
        b = left.body

        def sec(text, first=False):
            if not first:                                       # thin divider between groups
                tk.Frame(b, bg=BORDER, height=1).pack(fill="x", pady=(16, 0))
            ttk.Label(b, text=text, style="Section.TLabel").pack(anchor="w", pady=(12, 8))

        def grid(parent):
            """4-column form: caption | field | caption | field  (fields stretch)."""
            g = ttk.Frame(parent, style="Panel.TFrame"); g.pack(fill="x")
            g.columnconfigure(1, weight=1, uniform="f"); g.columnconfigure(3, weight=1, uniform="f")
            return g

        def field(g, r, label, w, label2=None, w2=None):
            """One form row; returns its widgets (so a row can be hidden). Without label2/w2 the field spans."""
            items = [ttk.Label(g, text=label, style="Panel.TLabel"), w]
            items[0].grid(row=r, column=0, sticky="w", pady=3, padx=(0, 10))
            if w2 is None:
                w.grid(row=r, column=1, columnspan=3, sticky="ew", pady=3)
            else:
                l2 = ttk.Label(g, text=label2, style="Field.TLabel")
                w.grid(row=r, column=1, sticky="ew", pady=3)
                l2.grid(row=r, column=2, sticky="e", pady=3, padx=(8, 6))
                w2.grid(row=r, column=3, sticky="ew", pady=3)
                items += [l2, w2]
            return items

        # --- output ---
        sec("OUTPUT DESIGN", first=True)
        ttk.Checkbutton(b, text="Use this design when cutting", variable=self.enabled,
                        style="Panel.TCheckbutton").pack(anchor="w", pady=(0, 6))
        g = grid(b)
        field(g, 0, "Canvas", ttk.Combobox(g, textvariable=self.canvas_var, values=list(CANVASES), state="readonly"))
        field(g, 1, "Video size %", ttk.Entry(g, textvariable=self.vsize, width=6))
        field(g, 2, "Video  X %", ttk.Entry(g, textvariable=self.vposx, width=6),
              "Y %", ttk.Entry(g, textvariable=self.vpos, width=6))
        field(g, 3, "Background", ttk.Entry(g, textvariable=self.bgc))

        # --- selected layer ---
        sec("SELECTED LAYER")
        self.sel_lbl = ttk.Label(b, text="", style="SelHead.TLabel")
        self.sel_lbl.pack(anchor="w", pady=(0, 6))
        p = grid(b)
        field(p, 0, "Name", ttk.Entry(p, textvariable=self.l_name))
        self.kind_box = ttk.Frame(p, style="Panel.TFrame")
        self.kind_box.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(4, 6))

        self.text_frame = ttk.Frame(self.kind_box, style="Panel.TFrame")
        ttk.Label(self.text_frame, text="Text   ·  {part}  {part02}  {total}", style="Field.TLabel").pack(anchor="w")
        self.l_text = tk.Text(self.text_frame, height=3, wrap="word", bg=PANEL2, fg="#e8e8ef", insertbackground="#e8e8ef",
                              relief="flat", highlightthickness=1, highlightbackground=BORDER,
                              highlightcolor=ACCENT_HOVER, font=("Segoe UI", 10), padx=6, pady=5)
        self.l_text.pack(fill="x", pady=(3, 0))
        self.l_text.bind("<KeyRelease>", self._layer_changed)

        self.image_frame = ttk.Frame(self.kind_box, style="Panel.TFrame")
        ttk.Label(self.image_frame, text="Image file  ·  PNG with transparency works best",
                  style="Field.TLabel").pack(anchor="w")
        r2 = ttk.Frame(self.image_frame, style="Panel.TFrame"); r2.pack(fill="x", pady=(3, 0))
        ttk.Entry(r2, textvariable=self.l_path).pack(side="left", fill="x", expand=True)
        ttk.Button(r2, text="Browse", style="Chip.TButton", command=lambda: self.browse(self.l_path)).pack(side="left", padx=(6, 0))

        field(p, 2, "Position  X %", ttk.Entry(p, textvariable=self.l_x, width=6),
              "Y %", ttk.Entry(p, textvariable=self.l_y, width=6))
        self.size_lbl = field(p, 3, "Size", ttk.Entry(p, textvariable=self.l_size))[0]
        field(p, 4, "Time  start", ttk.Entry(p, textvariable=self.l_start, width=6),
              "end", ttk.Entry(p, textvariable=self.l_end, width=6))
        ttk.Label(p, text="Seconds inside each part. End 0 = until the part ends.",
                  style="Field.TLabel", wraplength=px(self, 335)).grid(row=5, column=0, columnspan=4, sticky="w", pady=(0, 4))
        self.text_only = [
            field(p, 6, "Colour", ttk.Entry(p, textvariable=self.l_color, width=8),
                  "Font", ttk.Combobox(p, textvariable=self.l_font, values=FONTS, state="readonly", width=10)),
            field(p, 7, "Box", ttk.Combobox(p, textvariable=self.l_box, values=["none", "filled", "outline"],
                                            state="readonly", width=8),
                  "colour", ttk.Entry(p, textvariable=self.l_boxcolor, width=10)),
        ]

        # --- per-part override ---
        sec("DIFFERENT FOR ONE PART")
        ttk.Label(b, text="Own text (or image) for one part. NONE hides the layer there;  \\n = new line.",
                  style="Field.TLabel", wraplength=px(self, 335)).pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(b, style="Panel.TFrame"); row.pack(fill="x")
        self.ov_combo = ttk.Combobox(row, textvariable=self.ov_part, state="readonly", width=8)
        self.ov_combo.pack(side="left")
        self.ov_combo.bind("<<ComboboxSelected>>", self._ov_part_changed)
        ttk.Entry(row, textvariable=self.ov_value).pack(side="left", fill="x", expand=True, padx=(8, 0))
        row = ttk.Frame(b, style="Panel.TFrame"); row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="Set", style="Chip.TButton", command=self.ov_set).pack(side="left")
        ttk.Button(row, text="Clear", style="Chip.TButton", command=self.ov_clear).pack(side="left", padx=4)
        ttk.Button(row, text="Browse image…", style="Chip.TButton",
                   command=lambda: self.browse(self.ov_value)).pack(side="left")
        self.ov_info = ttk.Label(b, text="", style="Field.TLabel", wraplength=px(self, 335))
        self.ov_info.pack(anchor="w", pady=(6, 0))

        # --- template ---
        sec("TEMPLATE")
        row = ttk.Frame(b, style="Panel.TFrame"); row.pack(fill="x")
        ttk.Button(row, text="💾  Save design…", style="Chip.TButton", command=self.save_design).pack(
            side="left", fill="x", expand=True)
        ttk.Button(row, text="📂  Load…", style="Chip.TButton", command=self.load_design).pack(
            side="left", fill="x", expand=True, padx=(6, 0))

        # --- right workspace: monitor on top (gets all spare height), tracks at the bottom ---
        right = ttk.Frame(self, padding=(12, 8, 12, 8)); right.pack(side="left", fill="both", expand=True)
        # monitor | tracks split by a draggable divider (drag it down for a bigger preview, up for more rows)
        split = ttk.PanedWindow(right, orient="vertical"); split.pack(fill="both", expand=True)
        monitor = ttk.Frame(split)
        # tracks start compact: ~30px toolbar + 130px timeline ≈ 160px in total
        tracks = tk.Frame(split, bg=BORDER, padx=1, pady=1)               # 1px border around the editor
        split.add(monitor, weight=1)
        split.add(tracks, weight=0)
        bar = ttk.Frame(tracks, style="Panel.TFrame", padding=(10, 4)); bar.pack(fill="x")
        ttk.Label(bar, text="TRACKS", style="Section.TLabel").pack(side="left", padx=(0, 10))
        for item in (("+ Text", lambda: self.add_layer("text")), ("+ Image", lambda: self.add_layer("image")), None,
                     ("Copy", self.copy_layer), ("Delete", self.del_layer), None,
                     ("▲", lambda: self.move(-1)), ("▼", lambda: self.move(1))):
            if item is None:                                               # small divider between groups
                tk.Frame(bar, bg=BORDER, width=1, height=18).pack(side="left", padx=6)
                continue
            ttk.Button(bar, text=item[0], width=max(3, len(item[0]) + 1), style="Tool.TButton",
                       command=item[1]).pack(side="left", padx=(0, 3))
        ttk.Label(bar, text="Row order = drawing order. Drag bar to move, drag edges to trim.",
                  style="Muted.TLabel").pack(side="left", padx=(10, 0))
        tbody = tk.Frame(tracks, bg=BG); tbody.pack(fill="both", expand=True)
        self.tl = TrackTimeline(tbody, self, height=130)
        tl_sb = ttk.Scrollbar(tbody, orient="vertical", command=self.tl.yview)
        self.tl.configure(yscrollcommand=tl_sb.set)
        tl_sb.pack(side="right", fill="y")
        self.tl.pack(side="left", fill="both", expand=True)

        # transport (ONE slim row under the monitor): part picker, refresh, scrubber, time readout
        scrub = ttk.Frame(monitor); scrub.pack(side="bottom", fill="x", pady=(6, 6))
        ttk.Label(scrub, text="Part", style="Bar.TLabel").pack(side="left")
        self.pv_combo = ttk.Combobox(scrub, textvariable=self.pv_part, state="readonly", width=8)
        self.pv_combo.pack(side="left", padx=(6, 4))
        self.pv_combo.bind("<<ComboboxSelected>>", self._pv_part_changed)
        ttk.Button(scrub, text="⟳", width=3, style="Tool.TButton",
                   command=lambda: self.schedule_preview(0)).pack(side="left")
        self.time_lbl = ttk.Label(scrub, text="0:00 / 0:00", style="Time.TLabel", width=11, anchor="e")
        self.time_lbl.pack(side="right")
        ttk.Label(scrub, text="Time in part", style="Bar.TLabel").pack(side="left", padx=(14, 0))
        self.scale = ttk.Scale(scrub, from_=0, to=60, variable=self.time_var, command=self._scrub_cmd)
        self.scale.pack(side="left", fill="x", expand=True, padx=10)

        # the monitor: takes ALL remaining height; status + hints float inside its corners
        self.pv_area = tk.Frame(monitor, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        self.pv_area.pack(fill="both", expand=True)
        self.pv_area.pack_propagate(False)
        self.pv_area.bind("<Configure>", self._area_resized)
        self.pv = tk.Canvas(self.pv_area, bg=PANEL, highlightthickness=0, width=300, height=300, takefocus=1)
        self.pv.pack(expand=True)
        self.pv.create_text(150, 150, text="Preview appears here", fill="#8b8b9a", tags="msg")
        corner = dict(bg=PANEL, fg=MUTED, font=("Segoe UI", 9))
        self.canvas_lbl = tk.Label(self.pv_area, text="", **corner)
        self.canvas_lbl.place(x=8, y=6)
        self.pv_status = tk.Label(self.pv_area, text="", wraplength=px(self, 420), justify="right", **corner)
        self.pv_status.place(relx=1.0, x=-8, y=6, anchor="ne")
        tk.Label(self.pv_area, text="Drag = move  ·  corner = resize  ·  arrows = nudge (Shift ×5)  ·  "
                                    "subtitles not shown here", **corner).place(x=8, rely=1.0, y=-4, anchor="sw")
        self.pv.bind("<Button-1>", self._pv_down)
        self.pv.bind("<B1-Motion>", self._pv_move)
        self.pv.bind("<ButtonRelease-1>", self._pv_up)
        self.pv.bind("<Motion>", self._pv_hover)
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            self.pv.bind(f"<{key}>", lambda e, dx=dx, dy=dy: self._nudge(dx, dy, e))

    # ================= time / parts =================
    def _idx(self, var=None):
        try:
            return int((var or self.pv_part).get().split()[-1]) - 1
        except Exception:
            return 0

    def part_duration(self):
        parts, i = self.app.parts, self._idx()
        return (parts[i][1] - parts[i][0]) if parts and i < len(parts) else 60.0

    def part_start(self):
        parts, i = self.app.parts, self._idx()
        return parts[i][0] if parts and i < len(parts) else 0.0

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
        self._ov_part_changed()

    def on_show(self):
        n = max(1, len(self.app.parts))
        vals = [f"Part {i + 1}" for i in range(n)]
        for combo, var in ((self.ov_combo, self.ov_part), (self.pv_combo, self.pv_part)):
            combo.config(values=vals)
            if var.get() not in vals:
                var.set(vals[0])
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
        self.vsize.set(f"{d.video_size:g}"); self.vpos.set(f"{d.video_y:g}"); self.bgc.set(d.bg)
        self.vposx.set(f"{d.video_x:g}")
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
        d.video_size = fnum(self.vsize, d.video_size, 10, 100)
        d.video_y = fnum(self.vpos, d.video_y, 0, 100)
        d.video_x = fnum(self.vposx, d.video_x, 0, 100)
        d.bg = self.bgc.get().strip() or "black"
        self._show_canvas()
        self._calc_max_dim()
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
        self.video_on = False
        self._select_layer(lid)

    def select_video(self):
        """The video box becomes the target (click it in the preview or the Video row in the tracks)."""
        self.video_on = True
        self.sel_lbl.config(text="\u25b6  Video  \u00b7  size / X / Y are in OUTPUT DESIGN")
        self.tl.redraw()
        self.draw_overlay()

    def _target(self, lid):
        return self.vtarget if lid == "video" else self.design.layer(lid)

    def _select_layer(self, lid):
        l = self.design.layer(lid)
        if not l:
            return
        self.sel = lid
        self._push_vars(l)
        self._loading = True
        self.l_name.set(l.name); self.l_path.set(l.path)
        self.l_color.set(l.color); self.l_font.set(l.font); self.l_box.set(l.box); self.l_boxcolor.set(l.box_color)
        self.l_text.delete("1.0", "end"); self.l_text.insert("1.0", l.text)
        self._loading = False
        is_text = l.kind == "text"
        self.text_frame.pack_forget(); self.image_frame.pack_forget()
        (self.text_frame if is_text else self.image_frame).pack(fill="x")
        self.size_lbl.config(text="Text size px" if is_text else "Width %")
        self.sel_lbl.config(text=f"{'T' if is_text else '▣'}  {l.name}  ·  {'text' if is_text else 'image'} layer")
        for row in self.text_only:
            for w in row:
                w.grid() if is_text else w.grid_remove()
        self._update_ov_info()
        self._ov_part_changed()
        self.tl.redraw()
        self.draw_overlay()

    def _push_vars(self, l):
        """Copy the numeric fields of a layer (or the video) into the entry boxes (no re-render)."""
        was = self._loading
        self._loading = True
        if l.kind == "video":
            self.vposx.set(f"{l.x:.1f}".rstrip("0").rstrip(".")); self.vpos.set(f"{l.y:.1f}".rstrip("0").rstrip("."))
            self.vsize.set(f"{l.size:.1f}".rstrip("0").rstrip("."))
            self._loading = was
            return
        self.l_x.set(f"{l.x:.1f}".rstrip("0").rstrip(".")); self.l_y.set(f"{l.y:.1f}".rstrip("0").rstrip("."))
        self.l_size.set(f"{l.size:.1f}".rstrip("0").rstrip("."))
        self.l_start.set(f"{l.start:g}"); self.l_end.set(f"{l.end:g}")
        self._loading = was

    def times_changed(self, layer):
        """Called by the timeline while a bar is dragged."""
        self._push_vars(layer)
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
        l.x, l.y = fnum(self.l_x, l.x, 0, 100), fnum(self.l_y, l.y, 0, 100)
        l.size = fnum(self.l_size, l.size, 1, 400)
        l.start, l.end = fnum(self.l_start, l.start, 0, 100000), fnum(self.l_end, l.end, 0, 100000)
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

    # ================= per-part overrides =================
    def _ov_part_changed(self, _e=None):
        if self.sel is None:
            return
        self.ov_value.set(self.design.overrides.get(f"{self.sel}:{self._idx(self.ov_part)}", ""))

    def ov_set(self):
        if self.sel is None or not self.ov_value.get().strip():
            messagebox.showinfo("Different for one part", "Type the text (or NONE) first."); return
        self.design.overrides[f"{self.sel}:{self._idx(self.ov_part)}"] = self.ov_value.get()
        self.pv_part.set(self.ov_part.get())
        self._pv_part_changed()
        self._update_ov_info(); self.schedule_preview(100)

    def ov_clear(self):
        if self.sel is None:
            return
        self.design.overrides.pop(f"{self.sel}:{self._idx(self.ov_part)}", None)
        self.ov_value.set("")
        self._update_ov_info(); self.schedule_preview(100)

    def _update_ov_info(self):
        items = sorted((int(k.split(":")[1]) + 1, v) for k, v in self.design.overrides.items()
                       if self.sel is not None and k.startswith(f"{self.sel}:"))
        self.ov_info.config(text=("Own values:  " + ",  ".join(f"Part {n}: {v[:20]}" for n, v in items))
                            if items else "No part-specific values for this layer.")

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
        self.app.design = d
        self.sel = None
        self._load_settings()
        self.reload_layers()
        self.schedule_preview(100)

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
        total = max(1, len(app.parts))
        idx = min(self._idx(), total - 1)
        rel = self.cur_time or 0.0
        at = 0.0
        if app.parts:
            s, e = app.parts[idx]
            at = min(s + rel, e - 0.1)
        self._pv_n += 1
        out = os.path.join(self._tmp, f"pv{self._pv_n}.png")
        design, video, ffmpeg, md = copy.deepcopy(self.design), app.video, app.ffmpeg, self.max_dim
        if getattr(app, "layout", None) is not None and app.parts:
            clip, at = app.layout.source_at(at)          # same frame the export will use
            video = clip.path
        self._pv_W = CANVASES[design.canvas][0]
        self._pv_busy = True
        self.pv_status.config(text="Rendering preview…")

        def work():
            try:
                render_preview(ffmpeg, video, at, design, idx, total, out, md, rel_t=rel)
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
        i = getattr(self.app, "main_info", None)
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
        val = resolve(d, l, self._idx(), max(1, len(self.app.parts)))
        if not val or not val.strip() or not active_at(l, self.cur_time or 0.0):
            return None
        if l.kind == "image":
            if not os.path.isfile(val):
                return None
            sz = image_size(self.app.ffprobe, val) or (1, 1)
            w = W * l.size / 100
            h = w * sz[1] / sz[0]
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
                c.create_rectangle(x1 - 6, y1 - 6, x1 + 6, y1 + 6, fill=ACCENT_HOVER, outline="white", tags="ov")
                ty = y0 - 18 if y0 >= 18 else y1 + 2
                t = c.create_text(x0 + 6, ty + 8, text=l.name, anchor="w", fill="white",
                                  font=("Segoe UI", 8, "bold"), tags="ov")
                bx = c.bbox(t)
                c.tag_lower(c.create_rectangle(x0, ty, bx[2] + 6, ty + 16, fill=ACCENT_HOVER, outline="",
                                               tags="ov"), t)
            else:
                c.create_rectangle(x0, y0, x1, y1, outline="#7c7c8a", dash=(3, 3), tags="ov")

    def _hit(self, e):
        """('resize'|'move', layer, geom) for the thing under the mouse, else None."""
        sc = self.pv_scale
        sel = self.vtarget if self.video_on else (self.design.layer(self.sel) if self.sel is not None else None)
        if sel:
            g = self._geom(sel)
            if g and abs(e.x - (g[0][0] + g[0][2]) * sc) <= 9 and abs(e.y - (g[0][1] + g[0][3]) * sc) <= 9:
                return "resize", sel, g
        ox, oy = e.x / sc, e.y / sc
        for l in reversed(self.design.layers):
            g = self._geom(l)
            if g:
                b = g[0]
                if b[0] <= ox <= b[0] + b[2] and b[1] <= oy <= b[1] + b[3]:
                    return "move", l, g
        g = self._video_geom()
        b = g[0]
        if b[0] <= ox <= b[0] + b[2] and b[1] <= oy <= b[1] + b[3]:
            return "move", self.vtarget, g
        return None

    def _pv_hover(self, e):
        if self._pv_img is None or self._pdrag:
            return
        h = self._hit(e)
        self.pv.config(cursor=RESIZE_CURSOR if h and h[0] == "resize" else ("fleur" if h else ""))

    def _pv_down(self, e):
        self.pv.focus_set()
        if self._pv_img is None:
            return
        h = self._hit(e)
        if not h:
            return
        mode, l, g = h
        if self._pv_job:                                  # no re-render in the middle of a drag (avoids jumps)
            self.after_cancel(self._pv_job); self._pv_job = None
        if l.kind == "video":
            if not self.video_on:
                self.select_video()
        elif l.id != self.sel or self.video_on:
            self.select_layer_id(l.id)
        W, H = CANVASES[self.design.canvas]
        self._pdrag = dict(mode=mode, lid=l.id, x0=e.x, y0=e.y, box=g[0], wr=g[1], hr=g[2],
                           X=l.x, Y=l.y, size=l.size, W=W, H=H)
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
            self._ghost = (bl + (l.x - d["X"]) * denx / 100, bt + (l.y - d["Y"]) * deny / 100, bw, bh)
        else:
            f = max(0.1, (bw + dx) / bw)
            lo, hi = {"text": (6, 400), "video": (10, 100)}.get(l.kind, (2, 100))
            l.size = min(hi, max(lo, d["size"] * f))
            f = l.size / d["size"]
            nwr, nhr = wr * f, hr * f
            # keep the top-left edge where it was; if there was no free room on an axis (e.g. a full-width
            # video), keep its % instead - otherwise (W - wr) = 0 would snap it to the left / top edge
            if W - nwr > 1 and W - wr > 1:
                l.x = min(100.0, max(0.0, (W - wr) * d["X"] / 100 / (W - nwr) * 100))
            if H - nhr > 1 and H - hr > 1:
                l.y = min(100.0, max(0.0, (H - hr) * d["Y"] / 100 / (H - nhr) * 100))
            dxl = (W - nwr) * l.x / 100 - (W - wr) * d["X"] / 100     # how far the ref box's left / top moved
            dyt = (H - nhr) * l.y / 100 - (H - hr) * d["Y"] / 100
            self._ghost = (bl + dxl, bt + dyt, bw * f, bh * f)
        self._push_vars(l)
        self.draw_overlay()
        self._readout(l)

    def _pv_up(self, _e):
        if not self._pdrag:
            return
        self._pdrag, self._ghost = None, None
        self.draw_overlay()
        self.schedule_preview(0)
        self.tl.redraw()

    def _readout(self, l):
        size = f"{l.size:.0f}px" if l.kind == "text" else f"{l.size:.1f}%"
        self.pv_status.config(text=f"{l.name}:  X {l.x:.1f}%   Y {l.y:.1f}%   size {size}")

    def _nudge(self, dx, dy, e):
        l = self.vtarget if self.video_on else (self.design.layer(self.sel) if self.sel is not None else None)
        if not l:
            return "break"
        step = 1.0 if (e.state & 1) else 0.2
        l.x = min(100.0, max(0.0, l.x + dx * step))
        l.y = min(100.0, max(0.0, l.y + dy * step))
        self._push_vars(l)
        self.draw_overlay()
        self._readout(l)
        self.schedule_preview(500)
        return "break"