import tkinter as tk
from tkinter import ttk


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
        if not str(e.widget).startswith(str(self)):
            return
        if isinstance(e.widget, (ttk.Combobox, tk.Listbox, tk.Text)):
            return
        self.canvas.yview_scroll((-1 if (e.num == 4 or e.delta > 0) else 1) * 2, "units")