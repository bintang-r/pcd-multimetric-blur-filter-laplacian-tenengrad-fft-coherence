"""Popup inspeksi citra / grafik resolusi penuh & utilitas File Explorer."""

from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Optional

from PIL import Image, ImageOps, ImageTk

from app.gui.theme import FONTS, PALETTE


def open_in_explorer(target: Path) -> None:
    """Buka folder atau sorot file di File Explorer Windows."""
    if not target.exists():
        return
    if sys.platform == "win32":
        if target.is_file():
            subprocess.Popen(["explorer", "/select,", str(target)])
        else:
            os.startfile(str(target))  # type: ignore[attr-defined]


class ImageInspectorDialog(tk.Toplevel):
    """Jendela popup untuk melihat gambar/grafik secara penuh beserta metrik detail."""

    def __init__(
        self,
        parent: tk.Misc,
        image_path: Path,
        title: str,
        metadata_text: str = "",
    ) -> None:
        super().__init__(parent)
        self.title(title)
        self.configure(bg=PALETTE["surface"])
        self.geometry("1040x760")
        self.minsize(720, 520)
        self.transient(parent)
        self._photo: Optional[ImageTk.PhotoImage] = None

        top = ttk.Frame(self, style="Card.TFrame", padding=(14, 10))
        top.pack(fill="x")
        ttk.Label(top, text=title, style="Section.TLabel").pack(side="left")

        btn_box = ttk.Frame(top, style="Card.TFrame")
        btn_box.pack(side="right")
        ttk.Button(
            btn_box,
            text="Buka di Explorer",
            style="Outline.TButton",
            command=lambda: open_in_explorer(image_path),
        ).pack(side="left", padx=(0, 6))
        ttk.Button(btn_box, text="Tutup", style="Outline.TButton", command=self.destroy).pack(side="left")

        ttk.Separator(self, orient="horizontal").pack(fill="x")

        img_wrap = tk.Frame(self, bg=PALETTE["bg"])
        img_wrap.pack(fill="both", expand=True, padx=14, pady=12)

        self._img_label = tk.Label(img_wrap, bg=PALETTE["bg"])
        self._img_label.pack(expand=True)

        if metadata_text:
            ttk.Separator(self, orient="horizontal").pack(fill="x")
            meta_frame = tk.Frame(self, bg=PALETTE["surface"], padx=14, pady=10)
            meta_frame.pack(fill="x")
            tk.Label(
                meta_frame,
                text=metadata_text,
                bg=PALETTE["surface"],
                fg=PALETTE["ink_muted"],
                font=FONTS["mono"],
                justify="left",
                wraplength=980,
            ).pack(anchor="w")

        self._load_image(image_path)
        self.bind("<Escape>", lambda _e: self.destroy())

    def _load_image(self, image_path: Path) -> None:
        try:
            with Image.open(image_path) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((980, 600), Image.Resampling.LANCZOS)
                self._photo = ImageTk.PhotoImage(im)
                self._img_label.configure(image=self._photo)
        except Exception as exc:
            self._img_label.configure(
                text=f"Gagal memuat citra:\n{exc}",
                fg=PALETTE["danger"],
                font=FONTS["body_bold"],
            )
