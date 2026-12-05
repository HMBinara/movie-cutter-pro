import tkinter as tk
from tkinter import ttk
from ..config import BG, PANEL, PANEL2, BORDER, TEXT, MUTED, ACCENT, ACCENT_HOVER


def apply_styles(root):
    s = ttk.Style(root)
    try:
        s.theme_use("clam")
    except tk.TclError:
        pass
    F = "Segoe UI"
    root.option_add("*TCombobox*Listbox.background", PANEL2)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "white")
    root.option_add("*TCombobox*Listbox.font", (F, 10))

    s.configure(".", background=BG, foreground=TEXT, bordercolor=BORDER, focuscolor=BG, font=(F, 10))
    s.configure("TFrame", background=BG)
    s.configure("Panel.TFrame", background=PANEL)
    s.configure("Top.TFrame", background=PANEL)

    s.configure("TLabel", background=BG, foreground=TEXT)
    s.configure("Panel.TLabel", background=PANEL, foreground=TEXT)
    s.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=(F, 9))
    s.configure("Section.TLabel", background=PANEL, foreground=MUTED, font=(F, 9, "bold"))
    s.configure("Title.TLabel", background=PANEL, foreground=TEXT, font=(F, 15, "bold"))
    s.configure("Badge.TLabel", background=PANEL, foreground=MUTED, font=(F, 9))
    s.configure("Head.TLabel", background=BG, foreground=TEXT, font=(F, 12, "bold"))
    s.configure("Info.TLabel", background=BG, foreground=MUTED, font=(F, 10))
    s.configure("Status.TLabel", background=PANEL, foreground=MUTED)

    s.configure("TButton", background=PANEL2, foreground=TEXT, bordercolor=BORDER, padding=(12, 7), relief="flat")
    s.map("TButton", background=[("active", "#33333f"), ("disabled", PANEL)],
          foreground=[("disabled", "#5c5c6a")])
    s.configure("Chip.TButton", padding=(9, 4), font=(F, 9))
    s.configure("Tool.TButton", padding=(8, 2), font=(F, 9))          # compact toolbar (Design tab tracks)
    # Design tab
    s.configure("Field.TLabel", background=PANEL, foreground=MUTED, font=(F, 9))          # small field captions
    s.configure("Group.TLabel", background=PANEL, foreground="#a9a9bb", font=(F, 8, "bold"))  # section headers
    s.configure("SelHead.TLabel", background=PANEL, foreground=ACCENT_HOVER, font=(F, 11, "bold"))
    s.configure("Bar.TLabel", background=BG, foreground=MUTED, font=(F, 9))               # preview toolbar text
    s.configure("Time.TLabel", background=BG, foreground=TEXT, font=("Consolas", 10))
    s.configure("Horizontal.TScale", troughcolor=PANEL2, background=ACCENT, bordercolor=BG,
                lightcolor=ACCENT, darkcolor=ACCENT, gripcount=0, sliderlength=14, sliderthickness=14)
    s.map("Horizontal.TScale", background=[("active", ACCENT_HOVER)])
    s.configure("TPanedwindow", background=BG)
    s.configure("Sash", sashthickness=6, gripcount=0, background=BG, lightcolor=BG, darkcolor=BG)
    s.configure("Accent.TButton", background=ACCENT, foreground="white", font=(F, 11, "bold"),
                padding=(20, 10), bordercolor=ACCENT)
    s.map("Accent.TButton", background=[("active", ACCENT_HOVER), ("disabled", "#3b3678")],
          foreground=[("disabled", "#8d8ab8")])

    for w in ("TEntry", "TSpinbox", "TCombobox"):
        s.configure(w, fieldbackground=PANEL2, background=PANEL2, foreground=TEXT, insertcolor=TEXT,
                    bordercolor=BORDER, lightcolor=PANEL2, darkcolor=PANEL2, arrowcolor=MUTED, padding=5)
    s.map("TCombobox", fieldbackground=[("readonly", PANEL2)], foreground=[("readonly", TEXT)],
          selectbackground=[("readonly", PANEL2)], selectforeground=[("readonly", TEXT)])

    for w in ("Panel.TRadiobutton", "Panel.TCheckbutton"):
        s.configure(w, background=PANEL, foreground=TEXT, indicatorcolor=PANEL2, indicatorbackground=PANEL2)
        s.map(w, background=[("active", PANEL)], indicatorcolor=[("selected", ACCENT), ("active", "#33333f")])

    s.configure("Vertical.TScrollbar", background=PANEL2, troughcolor=BG, bordercolor=BG, arrowcolor=MUTED,
                lightcolor=PANEL2, darkcolor=PANEL2)
    s.configure("Horizontal.TProgressbar", troughcolor=PANEL2, background=ACCENT, bordercolor=PANEL,
                lightcolor=ACCENT, darkcolor=ACCENT, thickness=8)

    s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=32,
                borderwidth=0, font=(F, 10))
    s.map("Treeview", background=[("selected", PANEL)], foreground=[("selected", TEXT)])
    s.configure("Treeview.Heading", background=PANEL2, foreground=MUTED, font=(F, 9, "bold"),
                borderwidth=0, padding=(6, 7))
    s.map("Treeview.Heading", background=[("active", PANEL2)])
    s.configure("Tab.TButton", background=PANEL, foreground=MUTED, padding=(16, 8), relief="flat", font=(F, 10, "bold"))
    s.map("Tab.TButton", background=[("active", PANEL2)], foreground=[("active", TEXT)])
    s.configure("TabOn.TButton", background=ACCENT, foreground="white", padding=(16, 8), relief="flat", font=(F, 10, "bold"))
    s.map("TabOn.TButton", background=[("active", ACCENT_HOVER)])