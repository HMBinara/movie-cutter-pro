"""ttk styles for the dark studio theme. Colours / fonts come from app.config (= frontend/style.css tokens)."""
import tkinter as tk
from tkinter import ttk

from app.config import (BG, PANEL, PANEL2, PANEL3, BORDER, TEXT, MUTED, ACCENT, ACCENT_HOVER, ACCENT_DISABLED,
                        FONT as F, MONO)


def apply_styles(root):
    s = ttk.Style(root)
    try:
        s.theme_use("clam")
    except tk.TclError:
        pass
    root.option_add("*TCombobox*Listbox.background", PANEL2)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "white")
    root.option_add("*TCombobox*Listbox.font", (F, 10))
    root.option_add("*TCombobox*Listbox.borderWidth", 0)

    s.configure(".", background=BG, foreground=TEXT, bordercolor=BORDER, focuscolor=BG, font=(F, 10))
    s.configure("TFrame", background=BG)
    s.configure("Panel.TFrame", background=PANEL)
    s.configure("Top.TFrame", background=PANEL)

    # text
    s.configure("TLabel", background=BG, foreground=TEXT)
    s.configure("Panel.TLabel", background=PANEL, foreground=TEXT)
    s.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=(F, 9))
    s.configure("Section.TLabel", background=PANEL, foreground=MUTED, font=(F, 8, "bold"))
    s.configure("Group.TLabel", background=PANEL, foreground=MUTED, font=(F, 8, "bold"))
    s.configure("Field.TLabel", background=PANEL, foreground=MUTED, font=(F, 9))
    s.configure("Drawer.TLabel", background=PANEL, foreground=TEXT, font=(F, 12, "bold"))
    s.configure("SelHead.TLabel", background=PANEL, foreground=ACCENT_HOVER, font=(F, 11, "bold"))
    s.configure("Head.TLabel", background=BG, foreground=TEXT, font=(F, 12, "bold"))
    s.configure("Info.TLabel", background=BG, foreground=MUTED, font=(F, 10))
    s.configure("Status.TLabel", background=PANEL, foreground=MUTED, font=(F, 9))
    s.configure("Bar.TLabel", background=BG, foreground=MUTED, font=(F, 9))
    s.configure("Time.TLabel", background=BG, foreground=TEXT, font=(MONO, 10))

    # buttons: flat, no 3D edges
    flat = dict(relief="flat", borderwidth=0, lightcolor=PANEL2, darkcolor=PANEL2, bordercolor=PANEL2)
    s.configure("TButton", background=PANEL2, foreground=TEXT, padding=(12, 7), **flat)
    s.map("TButton", background=[("disabled", PANEL), ("active", PANEL3)],
          foreground=[("disabled", "#5a6075")], bordercolor=[("active", PANEL3)],
          lightcolor=[("active", PANEL3)], darkcolor=[("active", PANEL3)])
    s.configure("Chip.TButton", padding=(9, 4), font=(F, 9))
    s.configure("Tool.TButton", padding=(8, 3), font=(F, 9))
    s.configure("Ghost.TButton", background=PANEL, foreground=MUTED, padding=(6, 2), font=(F, 11),
                relief="flat", borderwidth=0, lightcolor=PANEL, darkcolor=PANEL, bordercolor=PANEL)
    s.map("Ghost.TButton", background=[("active", PANEL3)], foreground=[("active", TEXT)])
    s.configure("Accent.TButton", background=ACCENT, foreground="white", font=(F, 10, "bold"), padding=(22, 9),
                relief="flat", borderwidth=0, lightcolor=ACCENT, darkcolor=ACCENT, bordercolor=ACCENT)
    s.map("Accent.TButton", background=[("disabled", ACCENT_DISABLED), ("active", ACCENT_HOVER)],
          foreground=[("disabled", "#8d8ab8")], lightcolor=[("active", ACCENT_HOVER)],
          darkcolor=[("active", ACCENT_HOVER)], bordercolor=[("active", ACCENT_HOVER)])

    # inputs
    for w in ("TEntry", "TSpinbox", "TCombobox"):
        s.configure(w, fieldbackground=PANEL2, background=PANEL2, foreground=TEXT, insertcolor=TEXT,
                    bordercolor=BORDER, lightcolor=PANEL2, darkcolor=PANEL2, arrowcolor=MUTED, padding=6)
        s.map(w, bordercolor=[("focus", ACCENT)], lightcolor=[("focus", PANEL2)])
    s.map("TCombobox", fieldbackground=[("readonly", PANEL2)], foreground=[("readonly", TEXT)],
          selectbackground=[("readonly", PANEL2)], selectforeground=[("readonly", TEXT)],
          bordercolor=[("focus", ACCENT)])
    for w in ("Panel.TRadiobutton", "Panel.TCheckbutton"):
        s.configure(w, background=PANEL, foreground=TEXT, indicatorcolor=PANEL2, indicatorbackground=PANEL2,
                    indicatorrelief="flat", bordercolor=BORDER)
        s.map(w, background=[("active", PANEL)], indicatorcolor=[("selected", ACCENT), ("active", PANEL3)])

    # sliders, bars, panes
    s.configure("Horizontal.TScale", troughcolor=PANEL2, background=ACCENT, bordercolor=BG,
                lightcolor=ACCENT, darkcolor=ACCENT, gripcount=0, sliderlength=14, sliderthickness=14)
    s.map("Horizontal.TScale", background=[("active", ACCENT_HOVER)])
    s.configure("Horizontal.TProgressbar", troughcolor=PANEL2, background=ACCENT, bordercolor=PANEL,
                lightcolor=ACCENT, darkcolor=ACCENT, thickness=6)
    for w in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        s.configure(w, background=PANEL2, troughcolor=PANEL, bordercolor=PANEL, arrowcolor=MUTED,
                    lightcolor=PANEL2, darkcolor=PANEL2, gripcount=0, arrowsize=11)
        s.map(w, background=[("active", PANEL3)])
    s.configure("TPanedwindow", background=BG)
    s.configure("Sash", sashthickness=6, gripcount=0, background=BG, lightcolor=BG, darkcolor=BG)

    # parts table
    s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])          # no 3D border around the table
    s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=32,
                borderwidth=0, font=(F, 10))
    s.map("Treeview", background=[("selected", PANEL)], foreground=[("selected", TEXT)])
    s.configure("Treeview.Heading", background=PANEL2, foreground=MUTED, font=(F, 8, "bold"),
                borderwidth=0, padding=(6, 7), relief="flat")
    s.map("Treeview.Heading", background=[("active", PANEL2)])
