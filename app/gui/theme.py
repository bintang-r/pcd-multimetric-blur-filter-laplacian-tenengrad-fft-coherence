"""Tema visual & konfigurasi DPI untuk antarmuka desktop native Windows."""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from tkinter import ttk

PALETTE = {
    "bg": "#F7F9F7",
    "surface": "#FFFFFF",
    "surface_alt": "#EEF3EF",
    "border": "#D4DFD6",
    "ink": "#142219",
    "ink_muted": "#4A5D52",
    "primary": "#157A4B",
    "primary_hover": "#0F5E39",
    "primary_tint": "#E6F4EC",
    "soft": "#C47F00",
    "soft_tint": "#FDF4E2",
    "danger": "#C8322B",
    "danger_hover": "#A42520",
    "danger_tint": "#FDECEC",
    "dark_btn": "#1F3226",
    "dark_btn_hover": "#2D4737",
}

FONTS = {
    "title": ("Segoe UI", 13, "bold"),
    "subtitle": ("Segoe UI", 9),
    "section": ("Segoe UI", 10, "bold"),
    "body": ("Segoe UI", 9),
    "body_bold": ("Segoe UI", 9, "bold"),
    "small": ("Segoe UI", 8),
    "mono": ("Consolas", 9),
    "mono_bold": ("Consolas", 9, "bold"),
    "kpi": ("Consolas", 15, "bold"),
    "percent": ("Consolas", 14, "bold"),
}


def enable_dpi_awareness() -> None:
    """Aktifkan DPI awareness di Windows agar teks dan grafik tajam."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def apply_theme(root: tk.Tk) -> ttk.Style:
    """Konfigurasikan gaya ttk bersih bergaya laboratorium optik."""
    root.configure(bg=PALETTE["bg"])
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    style.configure(".", font=FONTS["body"], background=PALETTE["bg"], foreground=PALETTE["ink"])
    style.configure("TFrame", background=PALETTE["bg"])
    style.configure("Card.TFrame", background=PALETTE["surface"])
    style.configure("TLabel", background=PALETTE["bg"], foreground=PALETTE["ink"])
    style.configure("Card.TLabel", background=PALETTE["surface"], foreground=PALETTE["ink"])
    style.configure("Muted.TLabel", background=PALETTE["surface"], foreground=PALETTE["ink_muted"], font=FONTS["small"])
    style.configure("Section.TLabel", background=PALETTE["surface"], foreground=PALETTE["ink"], font=FONTS["section"])

    style.configure("TCheckbutton", background=PALETTE["surface"], foreground=PALETTE["ink"])
    style.map("TCheckbutton", background=[("active", PALETTE["surface"])])

    style.configure("TEntry", fieldbackground=PALETTE["surface"], bordercolor=PALETTE["border"], padding=5)
    style.configure("TCombobox", fieldbackground=PALETTE["surface"], bordercolor=PALETTE["border"], padding=4)
    style.configure("TSpinbox", fieldbackground=PALETTE["surface"], bordercolor=PALETTE["border"], padding=4)

    # Tombol aksi
    style.configure(
        "Primary.TButton",
        background=PALETTE["primary"],
        foreground="#FFFFFF",
        font=FONTS["body_bold"],
        padding=(12, 8),
        borderwidth=0,
    )
    style.map(
        "Primary.TButton",
        background=[("active", PALETTE["primary_hover"]), ("disabled", "#9DBEAD")],
        foreground=[("disabled", "#F2F7F4")],
    )

    style.configure(
        "Secondary.TButton",
        background=PALETTE["dark_btn"],
        foreground="#FFFFFF",
        font=FONTS["body_bold"],
        padding=(12, 8),
        borderwidth=0,
    )
    style.map(
        "Secondary.TButton",
        background=[("active", PALETTE["dark_btn_hover"]), ("disabled", "#9AA69E")],
        foreground=[("disabled", "#EEF2EF")],
    )

    style.configure(
        "Danger.TButton",
        background=PALETTE["danger"],
        foreground="#FFFFFF",
        font=FONTS["body_bold"],
        padding=(12, 8),
        borderwidth=0,
    )
    style.map("Danger.TButton", background=[("active", PALETTE["danger_hover"])])

    style.configure(
        "Outline.TButton",
        background=PALETTE["surface"],
        foreground=PALETTE["ink"],
        bordercolor=PALETTE["border"],
        padding=(10, 5),
        font=FONTS["body"],
    )
    style.map("Outline.TButton", background=[("active", PALETTE["surface_alt"])])

    style.configure(
        "ActiveTab.TButton",
        background=PALETTE["primary"],
        foreground="#FFFFFF",
        font=FONTS["body_bold"],
        padding=(10, 5),
        borderwidth=0,
    )
    style.map("ActiveTab.TButton", background=[("active", PALETTE["primary_hover"])])

    # Progress bar
    style.configure(
        "Green.Horizontal.TProgressbar",
        troughcolor=PALETTE["surface_alt"],
        background=PALETTE["primary"],
        bordercolor=PALETTE["border"],
        lightcolor=PALETTE["primary"],
        darkcolor=PALETTE["primary"],
        thickness=16,
    )
    style.configure(
        "Red.Horizontal.TProgressbar",
        troughcolor=PALETTE["surface_alt"],
        background=PALETTE["danger"],
        bordercolor=PALETTE["border"],
        lightcolor=PALETTE["danger"],
        darkcolor=PALETTE["danger"],
        thickness=16,
    )

    # Notebook & Treeview
    style.configure("TNotebook", background=PALETTE["bg"], borderwidth=0)
    style.configure("TNotebook.Tab", padding=(14, 7), font=FONTS["body_bold"], background=PALETTE["surface_alt"])
    style.map(
        "TNotebook.Tab",
        background=[("selected", PALETTE["surface"])],
        foreground=[("selected", PALETTE["primary"])],
    )

    style.configure(
        "Treeview",
        background=PALETTE["surface"],
        fieldbackground=PALETTE["surface"],
        foreground=PALETTE["ink"],
        rowheight=26,
        font=FONTS["body"],
    )
    style.configure(
        "Treeview.Heading",
        background=PALETTE["surface_alt"],
        foreground=PALETTE["ink"],
        font=FONTS["body_bold"],
        padding=(6, 5),
    )
    style.map("Treeview", background=[("selected", PALETTE["primary_tint"])], foreground=[("selected", PALETTE["ink"])])

    return style
