"""Shared Tk widgets of the studio UI: DPI helper, scroll frame, left tool rail and collapsible drawers."""
import tkinter as tk
from tkinter import ttk

from app.config import BG, PANEL, PANEL3, BORDER, TEXT, MUTED, ACCENT, ACCENT_SOFT, FONT


def px(widget, n):
    """n pixels at 100% Windows scaling -> real pixels at the current DPI (125% -> n * 1.25)."""
    return int(round(n * widget.winfo_fpixels("1i") / 96))


class ScrollFrame(ttk.Frame):
    """A frame with a vertical scrollbar. Put your widgets inside  .body"""

    def __init__(self, master, bg, width=380, style="Panel.TFrame", padding=(20, 14)):
        super().__init__(master, style=style)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, width=width)
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y"); self.canvas.pack(side="left", fill="both", expand=True)
        self.body = ttk.Frame(self.canvas, style=style, padding=padding)
        self._win = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(ev, self._wheel, add="+")

    def _wheel(self, e):
        if not str(e.widget).startswith(str(self)) or not self.winfo_ismapped():
            return
        if isinstance(e.widget, (ttk.Combobox, tk.Listbox, tk.Text)):
            return
        self.canvas.yview_scroll((-1 if (e.num == 4 or e.delta > 0) else 1) * 2, "units")


class Rail(tk.Frame):
    """Vertical tool rail on the far left: logo, one button (icon + label) per tool, a badge at the bottom.
    items = [(key, icon, label) or None (= divider)]; command(key) runs on click."""

    def __init__(self, master, items, command, width):
        super().__init__(master, bg=PANEL, width=width)
        self.pack_propagate(False)
        self.command, self.active, self.opened = command, None, False
        self._items = {}
        tk.Label(self, text="\U0001F3AC", bg=PANEL, fg=ACCENT, font=(FONT, 18)).pack(pady=(14, 14))
        for it in items:
            if it is None:
                tk.Frame(self, bg=BORDER, height=1).pack(fill="x", padx=18, pady=8)
                continue
            self._add(*it)
        tk.Frame(self, bg=BORDER, width=1).place(relx=1.0, x=-1, y=0, relheight=1.0)   # right hairline
        self.badge = tk.Label(self, text="", bg=PANEL, fg=MUTED, font=(FONT, 7), wraplength=width - 8,
                              justify="center")
        self.badge.pack(side="bottom", pady=(0, 12))

    def _add(self, key, icon, label):
        box = tk.Frame(self, bg=PANEL, cursor="hand2")
        box.pack(fill="x", padx=8, pady=2)
        bar = tk.Frame(box, bg=PANEL, width=3)
        bar.place(x=0, rely=0.2, relheight=0.6)
        ic = tk.Label(box, text=icon, bg=PANEL, fg=MUTED, font=(FONT, 15), cursor="hand2")
        ic.pack(pady=(8, 0))
        tx = tk.Label(box, text=label, bg=PANEL, fg=MUTED, font=(FONT, 8), cursor="hand2")
        tx.pack(pady=(0, 8))
        self._items[key] = (box, bar, ic, tx)
        for w in (box, ic, tx):
            w.bind("<Button-1>", lambda e, k=key: self.command(k))
            w.bind("<Enter>", lambda e, k=key: self._paint(k, hover=True))
            w.bind("<Leave>", lambda e, k=key: self._paint(k))

    def _paint(self, key, hover=False):
        box, bar, ic, tx = self._items[key]
        on = key == self.active
        bg = ACCENT_SOFT if on else (PANEL3 if hover else PANEL)
        for w in (box, ic, tx):
            w.config(bg=bg)
        ic.config(fg=ACCENT if on else (TEXT if hover else MUTED))
        tx.config(fg=TEXT if on or hover else MUTED)
        bar.config(bg=ACCENT if on and self.opened else bg)

    def set_active(self, key, opened=True):
        """Highlight the active tool; the accent bar shows that its drawer is open."""
        self.active, self.opened = key, opened
        for k in self._items:
            self._paint(k)


class Drawer(tk.Frame):
    """Collapsible side panel next to the rail: a header (title + close) and one scrollable page per tool.
    show(key) opens it on that page; hide() collapses it so the workspace gets the room.
    Set .before = the workspace widget so a re-opened drawer packs on its left."""

    def __init__(self, master, width, on_close=None):
        super().__init__(master, bg=PANEL, width=width)
        self.pack_propagate(False)
        self.on_close, self.before = on_close, None
        self.pages, self.titles, self.current = {}, {}, None
        head = ttk.Frame(self, style="Panel.TFrame", padding=(20, 14, 10, 4)); head.pack(fill="x")
        self.title = ttk.Label(head, text="", style="Drawer.TLabel")
        self.title.pack(side="left")
        ttk.Button(head, text="‹", style="Ghost.TButton", width=2, command=self.close).pack(side="right")
        tk.Frame(self, bg=BORDER, width=1).place(relx=1.0, x=-1, y=0, relheight=1.0)

    def add_page(self, key, title, padding=(20, 4, 20, 24)):
        page = ScrollFrame(self, bg=PANEL, width=10, padding=padding)
        self.pages[key], self.titles[key] = page, title
        return page.body

    @property
    def is_open(self):
        return bool(self.winfo_manager())

    def show(self, key):
        if self.current != key:
            if self.current:
                self.pages[self.current].pack_forget()
            self.pages[key].pack(fill="both", expand=True, padx=(0, 1))
            self.title.config(text=self.titles[key])
            self.current = key
        if not self.is_open:
            kw = {"before": self.before} if self.before is not None else {}
            self.pack(side="left", fill="y", **kw)

    def hide(self):
        if self.is_open:
            self.pack_forget()

    def close(self):
        self.hide()
        if self.on_close:
            self.on_close()


class CompletionDialog(tk.Toplevel):
    """Dark 'job finished' card: icon badge, title, headline, detail rows and buttons
    [extra actions] [Open folder] [Done]. summary = app.job.Completion. Enter / Esc close it."""

    BADGE = {"cut": "✂", "cut_design": "✔", "design": "✔"}

    def __init__(self, master, summary, on_open=None, actions=()):
        super().__init__(master, bg=PANEL)
        self.withdraw()
        self.title(summary.title)
        self.resizable(False, False)
        self.transient(master)
        tk.Frame(self, bg=ACCENT, height=3).pack(fill="x")                       # accent strip on top
        body = tk.Frame(self, bg=PANEL, padx=px(self, 26), pady=px(self, 20)); body.pack(fill="both")

        head = tk.Frame(body, bg=PANEL); head.pack(fill="x")
        d = px(self, 40)
        badge = tk.Canvas(head, width=d, height=d, bg=PANEL, highlightthickness=0)
        badge.create_oval(1, 1, d - 1, d - 1, fill=ACCENT_SOFT, outline=ACCENT, width=2)
        badge.create_text(d / 2, d / 2, text=self.BADGE.get(summary.kind, "✔"), fill=ACCENT,
                          font=(FONT, 14, "bold"))
        badge.pack(side="left", padx=(0, 14))
        titles = tk.Frame(head, bg=PANEL); titles.pack(side="left", fill="x")
        tk.Label(titles, text=summary.title, bg=PANEL, fg=TEXT, font=(FONT, 13, "bold")).pack(anchor="w")
        tk.Label(titles, text=summary.headline, bg=PANEL, fg=MUTED, font=(FONT, 10)).pack(anchor="w")

        card = tk.Frame(body, bg=BG, highlightthickness=1, highlightbackground=BORDER,
                        padx=px(self, 14), pady=px(self, 10))
        card.pack(fill="x", pady=(16, 18))
        card.columnconfigure(1, weight=1)
        for r, (label, value) in enumerate(summary.details):
            tk.Label(card, text=label, bg=BG, fg=MUTED, font=(FONT, 9)).grid(row=r, column=0, sticky="nw",
                                                                              pady=3, padx=(0, 18))
            tk.Label(card, text=value, bg=BG, fg=TEXT, font=(FONT, 9), wraplength=px(self, 380),
                     justify="left").grid(row=r, column=1, sticky="w", pady=3)

        row = tk.Frame(body, bg=PANEL); row.pack(fill="x")
        ttk.Button(row, text="Done", style="Accent.TButton", command=self.destroy).pack(side="right")
        if on_open and summary.folder:
            ttk.Button(row, text="Open folder", command=lambda: (on_open(), self.destroy())).pack(
                side="right", padx=(0, 8))
        for text, cmd in actions:
            ttk.Button(row, text=text, command=lambda c=cmd: (self.destroy(), c())).pack(side="left")
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Return>", lambda e: self.destroy())

        self.update_idletasks()                                    # centre over the main window
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_reqwidth()) // 2
        y = master.winfo_rooty() + (master.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.deiconify()
        self.grab_set()
        self.focus_set()
