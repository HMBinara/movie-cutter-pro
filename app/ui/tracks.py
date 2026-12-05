"""Multi-track timeline (CapCut style): one row per layer, a rounded clip bar = when the layer is visible in each part.
Click a row to select, drag a clip to move it, drag its edges to trim start / end, click the ruler to move the playhead.
Row 0 is the Video: its bar = the part of every part that is exported (design.video_start / video_end, through
the tab's _VideoTarget which has .start / .end like a layer); time outside it is shaded.
The canvas has a fixed height and scrolls vertically; the ruler stays pinned at the top.
All row maths uses canvas y (canvasy(e.y)); the ruler is hit-tested with window y (e.y < HEAD_H)."""
import tkinter as tk
import tkinter.font as tkfont
from ..config import BG, PANEL, PANEL2, BORDER, TEXT, MUTED
from ..design import video_window

ROW_H, HEAD_H, LABEL_W, PAD = 30, 22, 140, 14
BAR_PAD = 4                                   # gap between a clip bar and its row edges
KIND_COLOR = {"video": "#3a4a5c", "image": "#1f7a8c", "text": "#6a4fd6"}
KIND_ICON = {"video": "▶", "image": "▣", "text": "T"}
PLAYHEAD = "#ff4d5e"
TICK_STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)
WHEEL_PX = 30                                 # pixels per mouse-wheel notch


def mmss(t):
    t = int(round(t))
    return f"{t // 60}:{t % 60:02d}"


def _lighter(hex_color, f=0.25):
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(int(c + (255 - c) * f) for c in (r, g, b))


class TrackTimeline(tk.Canvas):
    def __init__(self, master, tab, height=150):
        super().__init__(master, bg=BG, highlightthickness=0, height=height, yscrollincrement=1)
        self.tab = tab
        self.T = 60.0
        self._drag = None
        self._font = tkfont.Font(family="Segoe UI", size=9)
        self._small = tkfont.Font(family="Segoe UI", size=8)
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Button-1>", self._down)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", self._up)
        self.bind("<Motion>", self._hover)
        self.bind("<Leave>", lambda e: self.config(cursor=""))
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind(ev, self._wheel)

    # ----- geometry -----
    def _bar_w(self):
        return max(60, self.winfo_width() - LABEL_W - PAD)

    def t2x(self, t):
        return LABEL_W + max(0.0, min(t, self.T)) / self.T * self._bar_w()

    def x2t(self, x):
        return max(0.0, min(self.T, (x - LABEL_W) / self._bar_w() * self.T))

    @staticmethod
    def _snap(t):
        return round(t * 2) / 2

    def _span(self, layer):
        """(start, effective_end) in seconds."""
        if layer.kind == "video":
            return video_window(self.tab.design, self.T)
        e = layer.end if layer.end > layer.start else self.T
        return layer.start, min(e, self.T)

    # ----- scrolling -----
    def yview(self, *args):
        """Used by the scrollbar; redraws the pinned ruler after scrolling."""
        r = super().yview(*args)
        if args:
            self._draw_ruler()
        return r

    def _wheel(self, e):
        if getattr(e, "num", 0) in (4, 5):
            notches = 1 if e.num == 4 else -1
        else:
            notches = (e.delta / 120) if abs(e.delta) >= 120 else (1 if e.delta > 0 else -1)
        self.yview_scroll(int(-notches * WHEEL_PX), "units")
        self._draw_ruler()
        return "break"

    # ----- drawing helpers -----
    def _rrect(self, x0, y0, x1, y1, r, **kw):
        """Rounded rectangle (smoothed polygon)."""
        r = max(0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
        pts = (x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
               x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0)
        return self.create_polygon(pts, smooth=True, **kw)

    def _fit(self, text, font, max_w):
        if max_w <= 12:
            return ""
        if font.measure(text) <= max_w:
            return text
        while text and font.measure(text + "…") > max_w:
            text = text[:-1]
        return text + "…" if text else ""

    # ----- drawing -----
    def redraw(self):
        self.delete("all")
        d = self.tab.design
        self.T = max(1.0, self.tab.part_duration())
        w = self.winfo_width()
        rows = len(d.layers) + 1
        bottom = HEAD_H + rows * ROW_H + 6
        self.config(scrollregion=(0, 0, w, bottom))
        # label column background + divider
        self.create_rectangle(0, 0, LABEL_W - 1, bottom + 2000, fill=PANEL, outline="")
        self.create_line(LABEL_W - 1, 0, LABEL_W - 1, bottom + 2000, fill=BORDER)
        part = self.tab._idx() + 1 if hasattr(self.tab, "_idx") else 1
        vs, ve = video_window(d, self.T)
        self._row(0, "video", "Video", f"Part {part}", vs, ve, selected=getattr(self.tab, "video_on", False),
                  open_end=(d.video_end <= d.video_start))
        self._clip_marks(vs, ve)
        for i, l in enumerate(d.layers, 1):
            s, e = self._span(l)
            self._row(i, l.kind, l.name, l.name, s, e, selected=(l.id == self.tab.sel and not getattr(self.tab, 'video_on', False)),
                      open_end=(l.end <= l.start))
        # shade the time that is NOT exported (outside the Video bar)
        for a, b in ((0.0, vs), (ve, self.T)):
            if b - a > 0.01:
                self.create_rectangle(self.t2x(a), HEAD_H, self.t2x(b), bottom, fill="#000000", outline="",
                                      stipple="gray50")
        # playhead line through all rows
        x = self.t2x(self.tab.cur_time)
        self.create_line(x, HEAD_H, x, bottom + 2000, fill=PLAYHEAD, width=1)
        self._draw_ruler()

    def _row(self, row, kind, label, bar_text, s, e, selected=False, open_end=False):
        top = HEAD_H + row * ROW_H
        w = self.winfo_width()
        color = KIND_COLOR.get(kind, "#6d5efc")
        # track lane
        if selected:
            self.create_rectangle(0, top, w, top + ROW_H, fill="#22223a", outline="")
        self.create_line(LABEL_W, top + ROW_H - 0.5, w, top + ROW_H - 0.5, fill=PANEL)
        # label column: icon badge + name
        cy = top + ROW_H / 2
        self._rrect(8, cy - 8, 24, cy + 8, 4, fill=color, outline="")
        self.create_text(16, cy, text=KIND_ICON.get(kind, "•"), fill="white", font=self._small)
        self.create_text(32, cy, text=self._fit(label, self._font, LABEL_W - 40), anchor="w",
                         fill=TEXT if (row and selected) else (MUTED if not row else "#c9c9d4"), font=self._font)
        # clip bar
        x0, x1 = self.t2x(s), max(self.t2x(e), self.t2x(s) + 10)
        y0, y1 = top + BAR_PAD, top + ROW_H - BAR_PAD
        self._rrect(x0, y0, x1, y1, 5, fill=color, outline="white" if selected else _lighter(color, 0.15),
                    width=2 if selected else 1)
        if x1 - x0 > 16:
            self.create_line(x0 + 4, y0 + 2, x1 - 4, y0 + 2, fill=_lighter(color, 0.3))    # subtle top highlight
        dur = mmss(e - s)
        room = x1 - x0 - 16
        if room > self._small.measure(dur) + 40:
            self.create_text(x1 - 8 - (6 if open_end else 0), cy, text=dur, anchor="e",
                             fill=_lighter(color, 0.6), font=self._small)
            room -= self._small.measure(dur) + 10
        self.create_text(x0 + 8 + (4 if selected else 0), cy, text=self._fit(bar_text, self._font, room),
                         anchor="w", fill="white", font=self._font)
        if open_end and row:
            self.create_text(x1 - 4, cy, text="›", fill="white", anchor="e", font=("Segoe UI", 10, "bold"))
        if selected:                                          # trim grips
            for gx in (x0 + 3, x1 - 3):
                self.create_line(gx, y0 + 6, gx, y1 - 6, fill="white", width=2)

    def _clip_marks(self, vs, ve):
        """Joined clips (Cut tab clip list) inside this part: a divider + the clip name on the Video bar."""
        app = self.tab.app
        lay = getattr(app, "layout", None)
        if lay is None or len(lay.clips) < 2 or not app.parts:
            return
        a, b = app.parts[min(self.tab._idx(), len(app.parts) - 1)]
        pieces = lay.pieces(a, b)
        if len(pieces) < 2:
            return
        top = HEAD_H + BAR_PAD
        for k, (clip, r0, r1) in enumerate(pieces):
            x0, x1 = self.t2x(max(r0, vs)), self.t2x(min(r1, ve))
            if k:
                self.create_line(self.t2x(r0), top + 2, self.t2x(r0), top + ROW_H - 2 * BAR_PAD - 2, fill="white",
                                 width=2)
            name = clip.path.replace("\\", "/").rsplit("/", 1)[-1]
            if x1 - x0 > 40 and k:
                self.create_text(x0 + 6, top + (ROW_H - 2 * BAR_PAD) / 2, anchor="w", fill="#cfe6ff",
                                 text=self._fit(name, self._small, x1 - x0 - 12), font=self._small)

    def _draw_ruler(self):
        """Time ruler drawn at the current scroll offset, so it never scrolls away."""
        self.delete("ruler")
        oy, w = self.canvasy(0), self.winfo_width()
        self.create_rectangle(0, oy, w, oy + HEAD_H, fill=PANEL2, outline="", tags="ruler")
        self.create_line(0, oy + HEAD_H - 0.5, w, oy + HEAD_H - 0.5, fill=BORDER, tags="ruler")
        self.create_rectangle(0, oy, LABEL_W - 1, oy + HEAD_H - 1, fill=PANEL, outline="", tags="ruler")
        self.create_text(10, oy + HEAD_H / 2, text="TRACK", anchor="w", fill=MUTED,
                         font=("Segoe UI", 7, "bold"), tags="ruler")
        px_per_s = self._bar_w() / self.T
        step = next((s for s in TICK_STEPS if s * px_per_s >= 70), TICK_STEPS[-1])
        minor = step / 5 if step * px_per_s >= 50 else step
        base = oy + HEAD_H - 1
        n = int(self.T / minor + 1e-6)
        for k in range(n + 1):
            t = k * minor
            x = self.t2x(t)
            major = abs(t / step - round(t / step)) < 1e-6
            self.create_line(x, base - (7 if major else 3), x, base, fill=MUTED if major else BORDER, tags="ruler")
            if major and (self.t2x(self.T) - x > 36 or t == 0):
                self.create_text(x + 3, oy + 7, text=mmss(t), fill=MUTED, anchor="w",
                                 font=self._small, tags="ruler")
        xe = self.t2x(self.T)
        self.create_line(xe, base - 7, xe, base, fill=MUTED, tags="ruler")
        self.create_text(xe - 2, oy + 7, text=mmss(self.T), fill=MUTED, anchor="e", font=self._small, tags="ruler")
        # playhead marker (pin)
        x = self.t2x(self.tab.cur_time)
        self.create_line(x, oy + 12, x, oy + HEAD_H, fill=PLAYHEAD, width=1, tags="ruler")
        self._rrect(x - 5, oy + 2, x + 5, oy + 12, 2, fill=PLAYHEAD, outline="", tags="ruler")
        self.create_polygon(x - 5, oy + 11, x + 5, oy + 11, x, oy + 16, fill=PLAYHEAD, outline="", tags="ruler")

    # ----- mouse -----
    def _row_layer(self, cy):
        """The layer on this row, or the tab's video target for row 0 (None if there is no such row)."""
        row = int((cy - HEAD_H) // ROW_H)
        if row == 0 and cy >= HEAD_H:
            return getattr(self.tab, "vtarget", None)
        layers = self.tab.design.layers
        return layers[row - 1] if 1 <= row <= len(layers) else None

    def _zone(self, layer, x):
        s, e = self._span(layer)
        x0, x1 = self.t2x(s), max(self.t2x(e), self.t2x(s) + 10)
        if abs(x - x0) <= 6:
            return "start"
        if abs(x - x1) <= 6:
            return "end"
        if x0 < x < x1:
            return "move"
        return None

    def _hover(self, e):
        if self._drag:
            return
        if e.y < HEAD_H:
            self.config(cursor="hand2" if e.x >= LABEL_W else ""); return
        l = self._row_layer(self.canvasy(e.y))
        z = self._zone(l, e.x) if l and e.x >= LABEL_W else None
        self.config(cursor={"start": "sb_h_double_arrow", "end": "sb_h_double_arrow", "move": "fleur"}.get(z, ""))

    def _down(self, e):
        if e.y < HEAD_H:                                  # ruler -> move playhead
            self._drag = ("scrub",)
            self.tab.set_time(self.x2t(e.x), quick=True)
            return
        cy = self.canvasy(e.y)
        layer = self._row_layer(cy)
        if not layer:
            return
        if layer.kind == "video":                         # Video row -> select the video (bar can be trimmed too)
            self.tab.select_video()
        else:
            self.tab.select_layer_id(layer.id)
        zone = self._zone(layer, e.x) if e.x >= LABEL_W else None
        if zone:
            s, eff = self._span(layer)
            self._drag = (zone, layer, s, eff, layer.end, self._snap(self.x2t(e.x)))

    def _move(self, e):
        if not self._drag:
            return
        if self._drag[0] == "scrub":
            self.tab.set_time(self.x2t(e.x), quick=True)
            return
        zone, l, s0, e0, rawend0, t0 = self._drag
        t = self._snap(self.x2t(e.x))
        if zone == "start":
            l.start = max(0.0, min(t, e0 - 0.5))
        elif zone == "end":
            end = max(l.start + 0.5, t)
            l.end = 0.0 if end >= self.T - 0.01 else end
        else:  # move
            length = e0 - s0
            ns = max(0.0, min(s0 + (t - t0), self.T - (length if rawend0 > s0 else 0.5)))
            l.start = ns
            if rawend0 > s0:
                l.end = ns + length
        self.tab.times_changed(l)

    def _up(self, _e):
        was = self._drag
        self._drag = None
        if was and was[0] != "scrub":
            self.tab.schedule_preview(0)
