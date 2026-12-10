"""Jendela utama aplikasi desktop Filterisasi Citra Digital Multi-Metrik."""

from __future__ import annotations

import os
import shutil
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, List, Optional

from PIL import Image, ImageOps, ImageTk

from app import __version__
from app.config import DEDUP_SCOPES, DEFAULT_PRESET, EXPORT_FORMATS, PRESETS, RunSettings
from app.gui.inspector import ImageInspectorDialog, open_in_explorer
from app.gui.theme import FONTS, PALETTE, apply_theme, enable_dpi_awareness
from app.services.job_manager import JobManager

EXPORT_LABEL_TO_CODE = {v: k for k, v in EXPORT_FORMATS.items()}
DEDUP_SCOPE_LABEL_TO_CODE = {v: k for k, v in DEDUP_SCOPES.items()}

REJECTION_LABELS = [
    ("TOLAK_BLUR_PARAH", "Blur parah / Out-of-focus"),
    ("TOLAK_MOTION_BLUR", "Motion blur / Tersapu"),
    ("TOLAK_PENCAHAYAAN", "Gelap / Silau / Polos"),
    ("TOLAK_RESOLUSI", "Resolusi terlalu kecil"),
    ("TOLAK_DUPLIKAT", "Duplikat (MD5 / dHash)"),
    ("TOLAK_RUSAK", "File korup / rusak"),
]

CHART_BUTTONS = [
    ("grafik_01", "1. Total & %"),
    ("grafik_02", "2. Per Kelas"),
    ("grafik_03", "3. Status Zona"),
    ("grafik_04", "4. Peta Blur"),
    ("grafik_05", "5. Skor"),
    ("grafik_06", "6. Analisis Duplikat"),
]

ZONE_META = {
    "rejected": (
        "Zona 1: Ditolak Blur",
        "Menampilkan foto ditolak (blur/motion/cahaya) mulai dari skor tertinggi agar mudah mengecek batas penolakan.",
    ),
    "soft": (
        "Zona 2: Soft Jelas",
        "Menampilkan foto paling soft yang tetap jelas dilihat (LOLOS_SOFT_JELAS).",
    ),
    "sharp": (
        "Zona 3: Lolos Tajam",
        "Sampel merata foto tajam berkualitas tinggi (LOLOS_TAJAM) dari seluruh folder/kelas.",
    ),
    "duplicate": (
        "Zona 4: Duplikat Dibuang",
        "Foto duplikat eksak (MD5) & near-duplicate visual (dHash) yang dibuang sementara versi tertajamnya tetap dipertahankan.",
    ),
}


def _fmt_num(val: Any) -> str:
    try:
        return f"{int(val):,}".replace(",", ".")
    except Exception:
        return "0"


def _fmt_sec(sec: Optional[float]) -> str:
    if sec is None:
        return "—"
    if sec < 60:
        return f"{sec:.1f} dtk"
    m = int(sec // 60)
    s = int(round(sec % 60))
    return f"{m}m {s}d"


class FilterCitraApp(tk.Tk):
    """Aplikasi desktop lokal untuk filterisasi citra digital 6-metrik."""

    def __init__(self, cache_root: Path) -> None:
        super().__init__()
        self.title(f"Filterisasi Citra Digital Multi-Metrik v{__version__}")
        self.geometry("1380x860")
        self.minsize(1100, 700)

        self.style = apply_theme(self)
        self.manager = JobManager(cache_root=cache_root)

        self._last_status: str = "idle"
        self._results: Optional[Dict[str, Any]] = None
        self._active_chart_key: str = "grafik_01"
        self._chart_photo: Optional[ImageTk.PhotoImage] = None
        self._active_zone: str = "rejected"
        self._thumb_refs: List[ImageTk.PhotoImage] = []
        self._record_page: int = 1
        self._record_total_pages: int = 1
        self._current_rows_by_iid: Dict[str, Dict[str, Any]] = {}
        self._history_by_iid: Dict[str, Dict[str, Any]] = {}
        self._export_outputs: Optional[Dict[str, Optional[str]]] = None

        self._init_vars()
        self._build_layout()
        self._restore_last_session()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(180, self._poll_status)

    def _init_vars(self) -> None:
        self.var_input = tk.StringVar()
        self.var_output = tk.StringVar()
        self.var_reextract = tk.BooleanVar(value=False)
        self.var_preset = tk.StringVar(value=DEFAULT_PRESET)

        self.var_coh = tk.StringVar(value="0.65")
        self.var_ten = tk.StringVar(value="350")
        self.var_pten = tk.StringVar(value="900")
        self.var_plap = tk.StringVar(value="22")
        self.var_clap = tk.StringVar(value="12")
        self.var_fft = tk.StringVar(value="0.015")
        self.var_ratio = tk.StringVar(value="0.0045")

        self.var_export_fmt = tk.StringVar(value=EXPORT_FORMATS["zip"])
        self.var_include_soft = tk.BooleanVar(value=True)
        self.var_rename_zone = tk.BooleanVar(value=True)
        self.var_save_before = tk.BooleanVar(value=True)
        self.var_dedup = tk.BooleanVar(value=True)
        self.var_dedup_scope = tk.StringVar(value=DEDUP_SCOPES["per_folder"])
        self.var_hamming = tk.IntVar(value=2)
        self.var_copy_orig = tk.BooleanVar(value=True)
        self.var_resize_max = tk.IntVar(value=0)
        self.var_jpeg_q = tk.IntVar(value=92)
        self.var_save_rejected = tk.BooleanVar(value=True)
        default_workers = min(8, max(2, os.cpu_count() or 4))
        self.var_workers = tk.IntVar(value=default_workers)

        self.var_search = tk.StringVar()
        self.var_filter_status = tk.StringVar(value="ALL")
        self.var_filter_folder = tk.StringVar(value="ALL")
        self.var_sort = tk.StringVar(value="Skor terendah dulu")

    # =========================================================================
    # PEMBANGUNAN LAYOUT UTAMA
    # =========================================================================
    def _build_layout(self) -> None:
        # Header atas
        header = tk.Frame(self, bg=PALETTE["surface"])
        header.pack(fill="x")

        left_h = tk.Frame(header, bg=PALETTE["surface"])
        left_h.pack(side="left", padx=18, pady=10)
        tk.Label(
            left_h,
            text="Filterisasi Citra Digital Multi-Metrik",
            bg=PALETTE["surface"],
            fg=PALETTE["ink"],
            font=FONTS["title"],
        ).pack(anchor="w")
        tk.Label(
            left_h,
            text="Variance of Laplacian • Tenengrad Sobel • ROI Patch Top-25% • Structure Tensor Coherence • 2D FFT — Mode Ambil Semua",
            bg=PALETTE["surface"],
            fg=PALETTE["ink_muted"],
            font=FONTS["small"],
        ).pack(anchor="w")

        self.lbl_status_pill = tk.Label(
            header,
            text="  Siap  ",
            bg=PALETTE["surface_alt"],
            fg=PALETTE["ink_muted"],
            font=FONTS["body_bold"],
            padx=10,
            pady=4,
            relief="solid",
            bd=1,
        )
        self.lbl_status_pill.pack(side="right", padx=18)

        tk.Frame(self, bg=PALETTE["border"], height=1).pack(fill="x")

        # Kontainer utama: Sidebar Kiri + Workspace Kanan
        body = tk.Frame(self, bg=PALETTE["bg"])
        body.pack(fill="both", expand=True)

        self._build_sidebar(body)
        tk.Frame(body, bg=PALETTE["border"], width=1).pack(side="left", fill="y")
        self._build_workspace(body)

    def _build_sidebar(self, parent: tk.Frame) -> None:
        outer = tk.Frame(parent, bg=PALETTE["surface"], width=360)
        outer.pack(side="left", fill="y")
        outer.pack_propagate(False)

        canvas = tk.Canvas(outer, bg=PALETTE["surface"], highlightthickness=0, bd=0)
        vbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vbar.set)
        vbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(canvas, bg=PALETTE["surface"], padx=16, pady=14)
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
        canvas.bind_all(
            "<MouseWheel>",
            lambda e: canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
            if e.widget.winfo_containing(e.x_root, e.y_root) and str(e.widget.winfo_containing(e.x_root, e.y_root)).startswith(str(outer))
            else None,
        )

        # 1) Sumber Dataset
        tk.Label(inner, text="1. Sumber Dataset (ZIP / Folder)", bg=PALETTE["surface"], fg=PALETTE["ink"], font=FONTS["section"]).pack(anchor="w")
        tk.Label(inner, text="Pilih file .zip/.rar/.7z atau lokasi folder citra:", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["small"]).pack(anchor="w", pady=(2, 4))

        self.ent_input = ttk.Entry(inner, textvariable=self.var_input, font=FONTS["mono"])
        self.ent_input.pack(fill="x")

        pick_row = tk.Frame(inner, bg=PALETTE["surface"])
        pick_row.pack(fill="x", pady=(6, 4))
        self.btn_pick_zip = ttk.Button(pick_row, text="Pilih File ZIP", style="Outline.TButton", command=self._pick_zip)
        self.btn_pick_zip.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.btn_pick_folder = ttk.Button(pick_row, text="Pilih Folder", style="Outline.TButton", command=self._pick_folder)
        self.btn_pick_folder.pack(side="left", fill="x", expand=True, padx=(4, 0))

        ttk.Checkbutton(inner, text="Ekstrak ulang arsip (abaikan cache)", variable=self.var_reextract).pack(anchor="w", pady=(2, 8))
        ttk.Separator(inner, orient="horizontal").pack(fill="x", pady=6)

        # 2) Folder Output
        tk.Label(inner, text="2. Folder Tujuan Output", bg=PALETTE["surface"], fg=PALETTE["ink"], font=FONTS["section"]).pack(anchor="w")
        tk.Label(
            inner,
            text="Kosongkan untuk menyimpan di folder yang sama dengan input:",
            bg=PALETTE["surface"],
            fg=PALETTE["ink_muted"],
            font=FONTS["small"],
            wraplength=310,
            justify="left",
        ).pack(anchor="w", pady=(2, 4))

        out_row = tk.Frame(inner, bg=PALETTE["surface"])
        out_row.pack(fill="x", pady=(0, 6))
        ttk.Entry(out_row, textvariable=self.var_output, font=FONTS["mono"]).pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.btn_pick_out = ttk.Button(out_row, text="Pilih", style="Outline.TButton", command=self._pick_output)
        self.btn_pick_out.pack(side="left")

        ttk.Separator(inner, orient="horizontal").pack(fill="x", pady=6)

        # 3) Preset Toleransi Blur
        tk.Label(inner, text="3. Tingkat Toleransi Blur", bg=PALETTE["surface"], fg=PALETTE["ink"], font=FONTS["section"]).pack(anchor="w")
        preset_values = list(PRESETS.keys()) + ["Custom"]
        self.cmb_preset = ttk.Combobox(inner, textvariable=self.var_preset, values=preset_values, state="readonly")
        self.cmb_preset.pack(fill="x", pady=(6, 4))
        self.cmb_preset.bind("<<ComboboxSelected>>", lambda _e: self._toggle_custom_panel())

        self.frm_custom = tk.Frame(inner, bg=PALETTE["surface_alt"], padx=8, pady=8, highlightbackground=PALETTE["border"], highlightthickness=1)
        custom_specs = [
            ("Max Coherence", self.var_coh, 0, 0),
            ("Min Tenengrad", self.var_ten, 0, 1),
            ("Min Patch Ten.", self.var_pten, 1, 0),
            ("Min Patch Lap.", self.var_plap, 1, 1),
            ("Min Center Lap.", self.var_clap, 2, 0),
            ("Min FFT HF", self.var_fft, 2, 1),
            ("Min Lap/Ten", self.var_ratio, 3, 0),
        ]
        self.frm_custom.columnconfigure(0, weight=1)
        self.frm_custom.columnconfigure(1, weight=1)
        for lbl_txt, var, r, c in custom_specs:
            cell = tk.Frame(self.frm_custom, bg=PALETTE["surface_alt"])
            cell.grid(row=r, column=c, sticky="ew", padx=3, pady=3)
            tk.Label(cell, text=lbl_txt, bg=PALETTE["surface_alt"], fg=PALETTE["ink_muted"], font=FONTS["small"]).pack(anchor="w")
            ttk.Entry(cell, textvariable=var, font=FONTS["mono"], width=12).pack(fill="x")

        ttk.Separator(inner, orient="horizontal").pack(fill="x", pady=8)

        # 4) Opsi Seleksi, Ekspor & Deduplikasi
        tk.Label(inner, text="4. Opsi Seleksi & Ekspor", bg=PALETTE["surface"], fg=PALETTE["ink"], font=FONTS["section"]).pack(anchor="w")

        ttk.Checkbutton(
            inner,
            text="Ambil foto Soft Jelas (LOLOS_SOFT_JELAS)",
            variable=self.var_include_soft,
            command=self._on_toggle_include_soft,
        ).pack(anchor="w", pady=(4, 0))
        ttk.Checkbutton(
            inner,
            text="Nama urut (tajam_001_001, soft_jelas_...)",
            variable=self.var_rename_zone,
        ).pack(anchor="w", pady=(3, 0))
        ttk.Checkbutton(
            inner,
            text="Buat arsip sebelum_hasil.zip",
            variable=self.var_save_before,
        ).pack(anchor="w", pady=(3, 6))

        tk.Label(inner, text="Format penyimpanan (hasil_seleksi / ditolak):", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["small"]).pack(anchor="w", pady=(2, 2))
        ttk.Combobox(
            inner,
            textvariable=self.var_export_fmt,
            values=list(EXPORT_FORMATS.values()),
            state="readonly",
        ).pack(fill="x", pady=(0, 6))

        self.chk_dedup = ttk.Checkbutton(inner, text="Buang foto duplikat (MD5 + dHash)", variable=self.var_dedup, command=self._toggle_dedup_panel)
        self.chk_dedup.pack(anchor="w")
        self.frm_dedup = tk.Frame(inner, bg=PALETTE["surface_alt"], padx=8, pady=6, highlightbackground=PALETTE["border"], highlightthickness=1)
        row_d1 = tk.Frame(self.frm_dedup, bg=PALETTE["surface_alt"])
        row_d1.pack(fill="x")
        tk.Label(row_d1, text="Batas Hamming dHash:", bg=PALETTE["surface_alt"], fg=PALETTE["ink_muted"], font=FONTS["small"]).pack(side="left")
        ttk.Spinbox(row_d1, from_=0, to=16, textvariable=self.var_hamming, width=6).pack(side="right")
        row_d2 = tk.Frame(self.frm_dedup, bg=PALETTE["surface_alt"])
        row_d2.pack(fill="x", pady=(5, 0))
        tk.Label(row_d2, text="Cakupan:", bg=PALETTE["surface_alt"], fg=PALETTE["ink_muted"], font=FONTS["small"]).pack(side="left")
        ttk.Combobox(row_d2, textvariable=self.var_dedup_scope, values=list(DEDUP_SCOPES.values()), state="readonly", width=18).pack(side="right")
        self.frm_dedup.pack(fill="x", pady=(4, 4))

        ttk.Checkbutton(inner, text="Salin file asli tanpa kompres ulang", variable=self.var_copy_orig, command=self._toggle_reencode_panel).pack(anchor="w", pady=(4, 0))
        self.frm_reencode = tk.Frame(inner, bg=PALETTE["surface_alt"], padx=8, pady=6)
        tk.Label(self.frm_reencode, text="Resize maks (px, 0=asli):", bg=PALETTE["surface_alt"], fg=PALETTE["ink_muted"], font=FONTS["small"]).grid(row=0, column=0, sticky="w")
        ttk.Spinbox(self.frm_reencode, from_=0, to=4096, increment=128, textvariable=self.var_resize_max, width=7).grid(row=0, column=1, sticky="e", padx=(6, 0))
        tk.Label(self.frm_reencode, text="Kualitas JPEG (70-100):", bg=PALETTE["surface_alt"], fg=PALETTE["ink_muted"], font=FONTS["small"]).grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Spinbox(self.frm_reencode, from_=70, to=100, textvariable=self.var_jpeg_q, width=7).grid(row=1, column=1, sticky="e", padx=(6, 0), pady=(4, 0))

        ttk.Checkbutton(inner, text="Simpan foto ditolak ke karantina terpisah", variable=self.var_save_rejected).pack(anchor="w", pady=(4, 8))

        wk_head = tk.Frame(inner, bg=PALETTE["surface"])
        wk_head.pack(fill="x")
        tk.Label(wk_head, text="Jumlah worker paralel:", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["small"]).pack(side="left")
        self.lbl_workers = tk.Label(wk_head, text=str(self.var_workers.get()), bg=PALETTE["surface"], fg=PALETTE["ink"], font=FONTS["mono_bold"])
        self.lbl_workers.pack(side="right")
        ttk.Scale(
            inner,
            from_=1,
            to=16,
            orient="horizontal",
            variable=self.var_workers,
            command=lambda v: self.lbl_workers.configure(text=str(int(float(v)))),
        ).pack(fill="x", pady=(2, 12))

        # 5) Tombol Aksi Utama
        self.btn_analyze = ttk.Button(inner, text="Mulai Analisis (Dry-Run)", style="Primary.TButton", command=self._start_analysis)
        self.btn_analyze.pack(fill="x", pady=(0, 6))

        self.btn_export = ttk.Button(inner, text="Ekspor Hasil & Laporan", style="Secondary.TButton", command=self._start_export, state="disabled")
        self.btn_export.pack(fill="x", pady=(0, 6))

        self.btn_cancel = ttk.Button(inner, text="Hentikan Proses", style="Danger.TButton", command=self._cancel_job)

    def _build_workspace(self, parent: tk.Frame) -> None:
        ws = tk.Frame(parent, bg=PALETTE["bg"], padx=16, pady=14)
        ws.pack(side="left", fill="both", expand=True)

        # Panel Progress Bar
        prog_card = tk.Frame(ws, bg=PALETTE["surface"], padx=14, pady=12, highlightbackground=PALETTE["border"], highlightthickness=1)
        prog_card.pack(fill="x", pady=(0, 12))

        top_p = tk.Frame(prog_card, bg=PALETTE["surface"])
        top_p.pack(fill="x")

        left_p = tk.Frame(top_p, bg=PALETTE["surface"])
        left_p.pack(side="left", fill="x", expand=True)
        self.lbl_phase = tk.Label(
            left_p,
            text="Siap",
            bg=PALETTE["primary_tint"],
            fg=PALETTE["primary"],
            font=FONTS["small"],
            padx=8,
            pady=2,
        )
        self.lbl_phase.pack(anchor="w")
        self.lbl_msg = tk.Label(
            left_p,
            text="Pilih file ZIP atau folder dataset di sebelah kiri lalu klik Mulai Analisis.",
            bg=PALETTE["surface"],
            fg=PALETTE["ink"],
            font=FONTS["body"],
            anchor="w",
        )
        self.lbl_msg.pack(fill="x", pady=(4, 6))

        self.lbl_pct = tk.Label(top_p, text="0.0%", bg=PALETTE["surface"], fg=PALETTE["ink"], font=FONTS["percent"])
        self.lbl_pct.pack(side="right", padx=(12, 0))

        self.pbar = ttk.Progressbar(prog_card, style="Green.Horizontal.TProgressbar", maximum=100.0, value=0.0)
        self.pbar.pack(fill="x")

        stats_p = tk.Frame(prog_card, bg=PALETTE["surface"])
        stats_p.pack(fill="x", pady=(6, 0))
        self.lbl_stat_count = tk.Label(stats_p, text="0 / 0 file", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["mono"])
        self.lbl_stat_count.pack(side="left", padx=(0, 18))
        self.lbl_stat_speed = tk.Label(stats_p, text="0 file/dtk", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["mono"])
        self.lbl_stat_speed.pack(side="left", padx=(0, 18))
        self.lbl_stat_elapsed = tk.Label(stats_p, text="Waktu: 0.0 dtk", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["mono"])
        self.lbl_stat_elapsed.pack(side="left", padx=(0, 18))
        self.lbl_stat_eta = tk.Label(stats_p, text="Estimasi sisa: —", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["mono"])
        self.lbl_stat_eta.pack(side="left")

        # Banner hasil ekspor (tersembunyi sebelum ekspor)
        self.frm_export_banner = tk.Frame(
            ws,
            bg=PALETTE["primary_tint"],
            padx=12,
            pady=8,
            highlightbackground="#9FD5B6",
            highlightthickness=1,
        )
        self.lbl_export_info = tk.Label(
            self.frm_export_banner,
            text="",
            bg=PALETTE["primary_tint"],
            fg=PALETTE["primary"],
            font=FONTS["body_bold"],
            anchor="w",
        )
        self.lbl_export_info.pack(side="left", fill="x", expand=True)
        self.btn_open_out = ttk.Button(self.frm_export_banner, text="Buka Hasil", style="Outline.TButton", command=self._open_exported_output)
        self.btn_open_out.pack(side="right", padx=(6, 0))
        self.btn_open_rep = ttk.Button(self.frm_export_banner, text="Buka Laporan", style="Outline.TButton", command=self._open_exported_report)
        self.btn_open_rep.pack(side="right")

        # 5 KPI Cards
        kpi_row = tk.Frame(ws, bg=PALETTE["bg"])
        kpi_row.pack(fill="x", pady=(0, 12))
        self._kpi_labels: Dict[str, tuple[tk.Label, tk.Label]] = {}
        kpi_specs = [
            ("total", "Total citra awal", PALETTE["border"]),
            ("pass", "Total terambil (Layak)", PALETTE["primary"]),
            ("split", "Tajam / Soft jelas", PALETTE["soft"]),
            ("reject", "Total ditolak", PALETTE["danger"]),
            ("score", "Skor rata-rata", PALETTE["border"]),
        ]
        for idx, (key, title, accent) in enumerate(kpi_specs):
            kpi_row.columnconfigure(idx, weight=1, uniform="kpi")
            card = tk.Frame(kpi_row, bg=PALETTE["surface"], highlightbackground=PALETTE["border"], highlightthickness=1)
            card.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 6, 0))
            tk.Frame(card, bg=accent, height=3).pack(fill="x")
            pad = tk.Frame(card, bg=PALETTE["surface"], padx=10, pady=8)
            pad.pack(fill="both", expand=True)
            tk.Label(pad, text=title, bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["small"]).pack(anchor="w")
            val_lbl = tk.Label(pad, text="—", bg=PALETTE["surface"], fg=PALETTE["ink"], font=FONTS["kpi"])
            val_lbl.pack(anchor="w", pady=(2, 0))
            sub_lbl = tk.Label(pad, text="Menunggu analisis", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["small"])
            sub_lbl.pack(anchor="w")
            self._kpi_labels[key] = (val_lbl, sub_lbl)

        # Notebook 5 Tab
        self.notebook = ttk.Notebook(ws)
        self.notebook.pack(fill="both", expand=True)

        self._build_tab_summary()
        self._build_tab_charts()
        self._build_tab_zones()
        self._build_tab_records()
        self._build_tab_history()

    # -------------------------------------------------------------------------
    # TAB 1: RINGKASAN & TABEL
    # -------------------------------------------------------------------------
    def _build_tab_summary(self) -> None:
        tab = tk.Frame(self.notebook, bg=PALETTE["surface"], padx=12, pady=12)
        self.notebook.add(tab, text="Ringkasan & Tabel")

        top = tk.Frame(tab, bg=PALETTE["surface"])
        top.pack(fill="x", pady=(0, 8))
        tk.Label(top, text="Tabel Sebelum vs Sesudah per Folder/Kelas", bg=PALETTE["surface"], fg=PALETTE["ink"], font=FONTS["section"]).pack(side="left")
        self.lbl_dataset_badge = tk.Label(top, text="", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["mono"])
        self.lbl_dataset_badge.pack(side="right")

        tbl_wrap = tk.Frame(tab, bg=PALETTE["surface"])
        tbl_wrap.pack(fill="both", expand=True)

        cols = ("folder", "sebelum", "terambil", "tajam", "soft", "duplikat", "ditolak", "pct_ok", "pct_no")
        self.tree_summary = ttk.Treeview(tbl_wrap, columns=cols, show="headings", height=6)
        headers = [
            ("folder", "Folder / Kelas", 205, "w"),
            ("sebelum", "Sebelum", 75, "e"),
            ("terambil", "Terambil", 80, "e"),
            ("tajam", "Tajam", 70, "e"),
            ("soft", "Soft", 65, "e"),
            ("duplikat", "Duplikat", 75, "e"),
            ("ditolak", "Ditolak", 75, "e"),
            ("pct_ok", "% Terambil", 88, "e"),
            ("pct_no", "% Ditolak", 85, "e"),
        ]
        for cid, txt, w, anc in headers:
            self.tree_summary.heading(cid, text=txt, anchor=anc)
            self.tree_summary.column(cid, width=w, anchor=anc, stretch=(cid == "folder"))
        self.tree_summary.tag_configure("total_row", background=PALETTE["primary_tint"], font=FONTS["body_bold"])

        vsb = ttk.Scrollbar(tbl_wrap, orient="vertical", command=self.tree_summary.yview)
        self.tree_summary.configure(yscrollcommand=vsb.set)
        self.tree_summary.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        tk.Label(tab, text="Rincian Alasan Penolakan", bg=PALETTE["surface"], fg=PALETTE["ink"], font=FONTS["section"]).pack(anchor="w", pady=(12, 6))
        rej_grid = tk.Frame(tab, bg=PALETTE["surface"])
        rej_grid.pack(fill="x")
        self._rej_labels: Dict[str, tk.Label] = {}
        for idx, (code, label) in enumerate(REJECTION_LABELS):
            r, c = divmod(idx, 3)
            rej_grid.columnconfigure(c, weight=1, uniform="rej")
            box = tk.Frame(rej_grid, bg=PALETTE["bg"], padx=10, pady=7, highlightbackground=PALETTE["border"], highlightthickness=1)
            box.grid(row=r, column=c, sticky="ew", padx=3, pady=3)
            tk.Label(box, text=label, bg=PALETTE["bg"], fg=PALETTE["ink"], font=FONTS["small"]).pack(side="left")
            cnt_lbl = tk.Label(box, text="0", bg=PALETTE["bg"], fg=PALETTE["ink"], font=FONTS["mono_bold"])
            cnt_lbl.pack(side="right")
            self._rej_labels[code] = cnt_lbl

        self.lbl_dedup_summary = tk.Label(
            tab,
            text="Analisis Duplikat: Menunggu analisis...",
            bg=PALETTE["bg"],
            fg=PALETTE["ink"],
            font=FONTS["mono"],
            padx=10,
            pady=6,
            anchor="w",
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        self.lbl_dedup_summary.pack(fill="x", pady=(8, 0))

    # -------------------------------------------------------------------------
    # TAB 2: 6 GRAFIK DIAGNOSTIK & ANALISIS DUPLIKAT
    # -------------------------------------------------------------------------
    def _build_tab_charts(self) -> None:
        tab = tk.Frame(self.notebook, bg=PALETTE["surface"], padx=12, pady=12)
        self.notebook.add(tab, text="Grafik Diagnostik (6)")

        bar = tk.Frame(tab, bg=PALETTE["surface"])
        bar.pack(fill="x", pady=(0, 8))

        self._chart_btns: Dict[str, ttk.Button] = {}
        for key, label in CHART_BUTTONS:
            btn = ttk.Button(
                bar,
                text=label,
                style="ActiveTab.TButton" if key == self._active_chart_key else "Outline.TButton",
                command=lambda k=key: self._select_chart(k),
            )
            btn.pack(side="left", padx=(0, 6))
            self._chart_btns[key] = btn

        action_bar = tk.Frame(tab, bg=PALETTE["surface"])
        action_bar.pack(fill="x", pady=(0, 8))
        self.lbl_chart_title = tk.Label(action_bar, text="Belum ada grafik. Jalankan analisis terlebih dahulu.", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["body_bold"])
        self.lbl_chart_title.pack(side="left")
        ttk.Button(action_bar, text="Simpan PNG...", style="Outline.TButton", command=self._save_current_chart).pack(side="right")
        ttk.Button(action_bar, text="Perbesar", style="Outline.TButton", command=self._zoom_current_chart).pack(side="right", padx=(0, 6))

        self.frm_chart_holder = tk.Frame(tab, bg=PALETTE["bg"], highlightbackground=PALETTE["border"], highlightthickness=1)
        self.frm_chart_holder.pack(fill="both", expand=True)
        self.lbl_chart_img = tk.Label(
            self.frm_chart_holder,
            text="Grafik hasil seleksi akan muncul otomatis di sini setelah analisis selesai.",
            bg=PALETTE["bg"],
            fg=PALETTE["ink_muted"],
            font=FONTS["body"],
        )
        self.lbl_chart_img.pack(fill="both", expand=True, padx=8, pady=8)
        self.frm_chart_holder.bind("<Configure>", lambda _e: self._render_active_chart())

    # -------------------------------------------------------------------------
    # TAB 3: PRATINJAU 3-ZONA
    # -------------------------------------------------------------------------
    def _build_tab_zones(self) -> None:
        tab = tk.Frame(self.notebook, bg=PALETTE["surface"], padx=12, pady=12)
        self.notebook.add(tab, text="Pratinjau 3-Zona")

        z_bar = tk.Frame(tab, bg=PALETTE["surface"])
        z_bar.pack(fill="x", pady=(0, 6))
        self._zone_btns: Dict[str, ttk.Button] = {}
        for zkey, (zlabel, _desc) in ZONE_META.items():
            btn = ttk.Button(
                z_bar,
                text=zlabel,
                style="ActiveTab.TButton" if zkey == self._active_zone else "Outline.TButton",
                command=lambda k=zkey: self._select_zone(k),
            )
            btn.pack(side="left", padx=(0, 6))
            self._zone_btns[zkey] = btn

        self.lbl_zone_desc = tk.Label(tab, text=ZONE_META[self._active_zone][1], bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["small"])
        self.lbl_zone_desc.pack(anchor="w", pady=(0, 8))

        wrap = tk.Frame(tab, bg=PALETTE["bg"], highlightbackground=PALETTE["border"], highlightthickness=1)
        wrap.pack(fill="both", expand=True)

        self.zone_canvas = tk.Canvas(wrap, bg=PALETTE["bg"], highlightthickness=0)
        z_vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.zone_canvas.yview)
        self.zone_canvas.configure(yscrollcommand=z_vsb.set)
        z_vsb.pack(side="right", fill="y")
        self.zone_canvas.pack(side="left", fill="both", expand=True)

        self.zone_inner = tk.Frame(self.zone_canvas, bg=PALETTE["bg"], padx=10, pady=10)
        self._zone_win = self.zone_canvas.create_window((0, 0), window=self.zone_inner, anchor="nw")
        self.zone_inner.bind("<Configure>", lambda _e: self.zone_canvas.configure(scrollregion=self.zone_canvas.bbox("all")))
        self.zone_canvas.bind("<Configure>", lambda e: self.zone_canvas.itemconfigure(self._zone_win, width=e.width))

    # -------------------------------------------------------------------------
    # TAB 4: EKSPLORASI AUDIT DATA
    # -------------------------------------------------------------------------
    def _build_tab_records(self) -> None:
        tab = tk.Frame(self.notebook, bg=PALETTE["surface"], padx=12, pady=12)
        self.notebook.add(tab, text="Eksplorasi Audit Data")

        bar = tk.Frame(tab, bg=PALETTE["surface"])
        bar.pack(fill="x", pady=(0, 8))

        ttk.Entry(bar, textvariable=self.var_search, width=26).pack(side="left", padx=(0, 6))
        self.var_search.trace_add("write", lambda *_a: self._refresh_records(reset_page=True))

        status_opts = [
            "ALL",
            "PASS",
            "REJECT",
            "LOLOS_TAJAM",
            "LOLOS_SOFT_JELAS",
            "TOLAK_BLUR_PARAH",
            "TOLAK_MOTION_BLUR",
            "TOLAK_PENCAHAYAAN",
            "TOLAK_RESOLUSI",
            "TOLAK_DUPLIKAT",
            "TOLAK_RUSAK",
        ]
        cmb_st = ttk.Combobox(bar, textvariable=self.var_filter_status, values=status_opts, state="readonly", width=18)
        cmb_st.pack(side="left", padx=(0, 6))
        cmb_st.bind("<<ComboboxSelected>>", lambda _e: self._refresh_records(reset_page=True))

        self.cmb_folder = ttk.Combobox(bar, textvariable=self.var_filter_folder, values=["ALL"], state="readonly", width=20)
        self.cmb_folder.pack(side="left", padx=(0, 6))
        self.cmb_folder.bind("<<ComboboxSelected>>", lambda _e: self._refresh_records(reset_page=True))

        self._sort_map = {
            "Skor terendah dulu": ("quality_score", "asc"),
            "Skor tertinggi dulu": ("quality_score", "desc"),
            "Patch Lap terendah": ("patch_lap_top25", "asc"),
            "Coherence tertinggi": ("coherence", "desc"),
            "FFT HF terendah": ("fft_hf_ratio", "asc"),
            "Nama file A-Z": ("filename", "asc"),
        }
        cmb_sort = ttk.Combobox(bar, textvariable=self.var_sort, values=list(self._sort_map.keys()), state="readonly", width=19)
        cmb_sort.pack(side="left")
        cmb_sort.bind("<<ComboboxSelected>>", lambda _e: self._refresh_records(reset_page=True))

        wrap = tk.Frame(tab, bg=PALETTE["surface"])
        wrap.pack(fill="both", expand=True)

        cols = ("file", "folder", "status", "skor", "plap", "coh", "fft", "alasan")
        self.tree_records = ttk.Treeview(wrap, columns=cols, show="headings")
        col_specs = [
            ("file", "Nama File", 175, "w"),
            ("folder", "Folder/Kelas", 130, "w"),
            ("status", "Status", 130, "w"),
            ("skor", "Skor", 60, "e"),
            ("plap", "pLap25", 70, "e"),
            ("coh", "Coh", 60, "e"),
            ("fft", "FFT HF", 70, "e"),
            ("alasan", "Alasan Keputusan (Klik 2x untuk lihat foto)", 240, "w"),
        ]
        for cid, txt, w, anc in col_specs:
            self.tree_records.heading(cid, text=txt, anchor=anc)
            self.tree_records.column(cid, width=w, anchor=anc, stretch=(cid == "alasan"))

        r_vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree_records.yview)
        self.tree_records.configure(yscrollcommand=r_vsb.set)
        self.tree_records.pack(side="left", fill="both", expand=True)
        r_vsb.pack(side="right", fill="y")
        self.tree_records.bind("<Double-1>", self._on_record_double_click)

        foot = tk.Frame(tab, bg=PALETTE["surface"])
        foot.pack(fill="x", pady=(8, 0))
        self.lbl_rec_count = tk.Label(foot, text="0 data", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["mono"])
        self.lbl_rec_count.pack(side="left")
        self.btn_next_page = ttk.Button(foot, text="Berikutnya", style="Outline.TButton", command=self._next_page)
        self.btn_next_page.pack(side="right")
        self.lbl_page = tk.Label(foot, text="1 / 1", bg=PALETTE["surface"], fg=PALETTE["ink"], font=FONTS["mono_bold"], padx=10)
        self.lbl_page.pack(side="right")
        self.btn_prev_page = ttk.Button(foot, text="Sebelumnya", style="Outline.TButton", command=self._prev_page)
        self.btn_prev_page.pack(side="right")

    # -------------------------------------------------------------------------
    # TAB 5: RIWAYAT PROSES (PERSISTEN ANTAR SESI)
    # -------------------------------------------------------------------------
    def _build_tab_history(self) -> None:
        tab = tk.Frame(self.notebook, bg=PALETTE["surface"], padx=12, pady=12)
        self.notebook.add(tab, text="Riwayat Proses")

        bar = tk.Frame(tab, bg=PALETTE["surface"])
        bar.pack(fill="x", pady=(0, 8))

        ttk.Button(bar, text="Muat Hasil Terpilih", style="Primary.TButton", command=self._load_selected_history).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Buka Output / Laporan", style="Outline.TButton", command=self._open_selected_history_output).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Hapus Terpilih", style="Outline.TButton", command=self._delete_selected_history).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Bersihkan Semua", style="Outline.TButton", command=self._clear_all_history).pack(side="left")

        self.lbl_hist_count = tk.Label(bar, text="0 riwayat tersimpan", bg=PALETTE["surface"], fg=PALETTE["ink_muted"], font=FONTS["mono"])
        self.lbl_hist_count.pack(side="right")

        tk.Label(
            tab,
            text="Setiap proses analisis & ekspor otomatis tersimpan. Klik 2x baris riwayat untuk membuka kembali tabel, 5 grafik, dan pratinjau 3-zona.",
            bg=PALETTE["surface"],
            fg=PALETTE["ink_muted"],
            font=FONTS["small"],
        ).pack(anchor="w", pady=(0, 8))

        wrap = tk.Frame(tab, bg=PALETTE["surface"])
        wrap.pack(fill="both", expand=True)

        cols = ("waktu", "dataset", "preset", "awal", "terambil", "ditolak", "ekspor", "sumber")
        self.tree_history = ttk.Treeview(wrap, columns=cols, show="headings")
        col_specs = [
            ("waktu", "Waktu Proses", 135, "w"),
            ("dataset", "Dataset", 160, "w"),
            ("preset", "Preset", 125, "w"),
            ("awal", "Awal", 65, "e"),
            ("terambil", "Terambil (%)", 105, "e"),
            ("ditolak", "Ditolak", 65, "e"),
            ("ekspor", "Ekspor", 95, "w"),
            ("sumber", "Lokasi Sumber", 210, "w"),
        ]
        for cid, txt, w, anc in col_specs:
            self.tree_history.heading(cid, text=txt, anchor=anc)
            self.tree_history.column(cid, width=w, anchor=anc, stretch=(cid == "sumber"))

        h_vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree_history.yview)
        self.tree_history.configure(yscrollcommand=h_vsb.set)
        self.tree_history.pack(side="left", fill="both", expand=True)
        h_vsb.pack(side="right", fill="y")
        self.tree_history.bind("<Double-1>", lambda _e: self._load_selected_history())

    # =========================================================================
    # INTERAKSI KONTROL & DIALOG NATIVE
    # =========================================================================
    def _toggle_custom_panel(self) -> None:
        if self.var_preset.get() == "Custom":
            self.frm_custom.pack(fill="x", pady=(4, 6), after=self.cmb_preset)
        else:
            self.frm_custom.pack_forget()

    def _toggle_dedup_panel(self) -> None:
        if self.var_dedup.get():
            self.frm_dedup.pack(fill="x", pady=(4, 4), after=self.chk_dedup)
        else:
            self.frm_dedup.pack_forget()

    def _toggle_reencode_panel(self) -> None:
        if not self.var_copy_orig.get():
            self.frm_reencode.pack(fill="x", pady=(4, 4))
        else:
            self.frm_reencode.pack_forget()

    def _pick_zip(self) -> None:
        init_dir = str(Path(self.var_input.get()).parent) if self.var_input.get().strip() else str(Path.home())
        path = filedialog.askopenfilename(
            parent=self,
            title="Pilih File Arsip Dataset (.zip / .rar / .7z)",
            initialdir=init_dir if Path(init_dir).exists() else str(Path.home()),
            filetypes=[("Arsip Dataset", "*.zip *.rar *.7z"), ("Semua File", "*.*")],
        )
        if path:
            self.var_input.set(path)

    def _pick_folder(self) -> None:
        init_dir = self.var_input.get().strip() or str(Path.home())
        path = filedialog.askdirectory(
            parent=self,
            title="Pilih Folder Dataset Citra",
            initialdir=init_dir if Path(init_dir).exists() else str(Path.home()),
        )
        if path:
            self.var_input.set(path)

    def _pick_output(self) -> None:
        init_dir = self.var_output.get().strip() or self.var_input.get().strip() or str(Path.home())
        if Path(init_dir).is_file():
            init_dir = str(Path(init_dir).parent)
        path = filedialog.askdirectory(
            parent=self,
            title="Pilih Folder Tujuan Output",
            initialdir=init_dir if Path(init_dir).exists() else str(Path.home()),
        )
        if path:
            self.var_output.set(path)

    def _collect_settings(self) -> RunSettings:
        def _f(var: tk.StringVar, default: float) -> float:
            try:
                return float(var.get())
            except ValueError:
                return default

        return RunSettings(
            input_source=self.var_input.get().strip(),
            output_base_dir=self.var_output.get().strip(),
            reextract_zip=bool(self.var_reextract.get()),
            preset=self.var_preset.get(),
            custom_max_coherence=_f(self.var_coh, 0.65),
            custom_min_tenengrad=_f(self.var_ten, 350.0),
            custom_min_patch_tenengrad=_f(self.var_pten, 900.0),
            custom_min_patch_lap=_f(self.var_plap, 22.0),
            custom_min_center_lap=_f(self.var_clap, 12.0),
            custom_min_fft_hf=_f(self.var_fft, 0.015),
            custom_min_ratio=_f(self.var_ratio, 0.0045),
            export_format=EXPORT_LABEL_TO_CODE.get(self.var_export_fmt.get(), "zip"),
            include_soft_jelas=bool(self.var_include_soft.get()),
            rename_by_zone=bool(self.var_rename_zone.get()),
            save_before_archive=bool(self.var_save_before.get()),
            dedup_enabled=bool(self.var_dedup.get()),
            dedup_scope=DEDUP_SCOPE_LABEL_TO_CODE.get(self.var_dedup_scope.get(), "per_folder"),
            dhash_hamming=int(self.var_hamming.get()),
            copy_original=bool(self.var_copy_orig.get()),
            resize_max=int(self.var_resize_max.get()),
            jpeg_quality=int(self.var_jpeg_q.get()),
            save_rejected=bool(self.var_save_rejected.get()),
            overwrite_output=True,
            workers=max(1, int(self.var_workers.get())),
        )

    def _start_analysis(self) -> None:
        src = self.var_input.get().strip()
        if not src:
            messagebox.showwarning("Input Belum Dipilih", "Silakan pilih file ZIP atau folder dataset terlebih dahulu.")
            return
        try:
            self.frm_export_banner.pack_forget()
            self.manager.start_analysis(self._collect_settings())
        except Exception as exc:
            messagebox.showerror("Gagal Memulai Analisis", str(exc))

    def _on_toggle_include_soft(self) -> None:
        if not self.manager.is_running() and self._results is not None:
            updated = self.manager.set_include_soft_jelas(bool(self.var_include_soft.get()))
            if updated:
                self._load_results()

    def _start_export(self) -> None:
        settings = self._collect_settings()
        try:
            self.manager.start_export(
                {
                    "output_base_dir": settings.output_base_dir,
                    "export_format": settings.export_format,
                    "include_soft_jelas": settings.include_soft_jelas,
                    "rename_by_zone": settings.rename_by_zone,
                    "save_before_archive": settings.save_before_archive,
                    "copy_original": settings.copy_original,
                    "resize_max": settings.resize_max,
                    "jpeg_quality": settings.jpeg_quality,
                    "save_rejected": settings.save_rejected,
                    "overwrite_output": True,
                    "workers": settings.workers,
                }
            )
        except Exception as exc:
            messagebox.showerror("Gagal Memulai Ekspor", str(exc))

    def _cancel_job(self) -> None:
        self.manager.cancel()

    # =========================================================================
    # POLLING STATUS & PEMBARUAN UI REAL-TIME
    # =========================================================================
    def _poll_status(self) -> None:
        st = self.manager.get_status()
        running = st["status"] == "running"

        # Update status tombol
        self.btn_analyze.configure(state="disabled" if running else "normal")
        self.btn_export.configure(state="normal" if (not running and st["has_results"]) else "disabled")
        self.btn_pick_zip.configure(state="disabled" if running else "normal")
        self.btn_pick_folder.configure(state="disabled" if running else "normal")
        self.btn_pick_out.configure(state="disabled" if running else "normal")
        if running:
            if not self.btn_cancel.winfo_ismapped():
                self.btn_cancel.pack(fill="x", pady=(0, 6))
        else:
            if self.btn_cancel.winfo_ismapped():
                self.btn_cancel.pack_forget()

        # Header status pill
        if st["status"] == "running":
            pill_txt = "  Mengekspor...  " if st["job_type"] == "export" else "  Memproses...  "
            self.lbl_status_pill.configure(text=pill_txt, bg=PALETTE["primary_tint"], fg=PALETTE["primary"])
        elif st["status"] == "done":
            self.lbl_status_pill.configure(text="  Selesai  ", bg=PALETTE["primary_tint"], fg=PALETTE["primary"])
        elif st["status"] == "error":
            self.lbl_status_pill.configure(text="  Gagal  ", bg=PALETTE["danger_tint"], fg=PALETTE["danger"])
        elif st["status"] == "cancelled":
            self.lbl_status_pill.configure(text="  Dibatalkan  ", bg=PALETTE["soft_tint"], fg=PALETTE["soft"])
        else:
            self.lbl_status_pill.configure(text="  Siap  ", bg=PALETTE["surface_alt"], fg=PALETTE["ink_muted"])

        # Progress bar & stats
        self.lbl_phase.configure(text=st["phase_label"])
        self.lbl_msg.configure(text=st["message"])
        pct = float(st["percent"] or 0.0)
        self.lbl_pct.configure(text=f"{pct:.1f}%")
        self.pbar.configure(
            value=pct,
            style="Red.Horizontal.TProgressbar" if st["status"] == "error" else "Green.Horizontal.TProgressbar",
        )
        self.lbl_stat_count.configure(text=f"{_fmt_num(st['current'])} / {_fmt_num(st['total'])} file")
        self.lbl_stat_speed.configure(text=f"{st['speed']} file/dtk" if st["speed"] else "0 file/dtk")
        self.lbl_stat_elapsed.configure(text=f"Waktu: {_fmt_sec(st['elapsed_sec'])}")
        self.lbl_stat_eta.configure(
            text=f"Estimasi sisa: {_fmt_sec(st['eta_sec'])}" if (running and st["eta_sec"]) else "Estimasi sisa: —"
        )

        # Deteksi transisi selesai / error
        if self._last_status == "running" and st["status"] == "done":
            self._load_results()
            if st["job_type"] == "export":
                messagebox.showinfo("Ekspor Selesai", st["message"])
        elif self._last_status == "running" and st["status"] == "error":
            messagebox.showerror("Proses Gagal", st.get("error") or st["message"])

        self._last_status = st["status"]
        self.after(160, self._poll_status)

    # =========================================================================
    # RENDER HASIL ANALISIS, GRAFIK, 3-ZONA, DAN AUDIT DATA
    # =========================================================================
    def _load_results(self) -> None:
        res = self.manager.get_results()
        if not res:
            return
        self._results = res
        k = res["kpi"]

        self._kpi_labels["total"][0].configure(text=_fmt_num(k["total_sebelum"]))
        self._kpi_labels["total"][1].configure(text=f"{_fmt_num(k['jumlah_folder'])} folder/kelas")

        self._kpi_labels["pass"][0].configure(text=_fmt_num(k["total_terambil"]))
        self._kpi_labels["pass"][1].configure(text=f"{k['persen_terambil']}% dari total")

        self._kpi_labels["split"][0].configure(text=f"{_fmt_num(k['lolos_tajam'])} / {_fmt_num(k['lolos_soft'])}")
        soft_note = "Tajam + Soft diambil" if res.get("include_soft_jelas", True) else "Hanya Tajam (Soft tidak diambil)"
        self._kpi_labels["split"][1].configure(text=soft_note)

        self._kpi_labels["reject"][0].configure(text=_fmt_num(k["total_ditolak"]))
        self._kpi_labels["reject"][1].configure(text=f"{k['persen_ditolak']}% ditolak")

        self._kpi_labels["score"][0].configure(text=f"{k['skor_sebelum']} -> {k['skor_sesudah']}")
        self._kpi_labels["score"][1].configure(text="Skor sebelum vs sesudah")

        # Tabel ringkasan
        self.lbl_dataset_badge.configure(text=f"{res['dataset_name']} | {res['preset']}")
        for item in self.tree_summary.get_children():
            self.tree_summary.delete(item)
        for row in res["table"]:
            is_tot = row["Folder_Kelas"] == "TOTAL KESELURUHAN"
            self.tree_summary.insert(
                "",
                "end",
                values=(
                    row["Folder_Kelas"],
                    _fmt_num(row["Data_Sebelum"]),
                    _fmt_num(row["Data_Sesudah (Terambil)"]),
                    _fmt_num(row["Tajam"]),
                    _fmt_num(row["Soft_Terambil"]),
                    _fmt_num(row.get("Duplikat", 0)),
                    _fmt_num(row["Ditolak"]),
                    f"{row['Persen_Terambil (%)']}%",
                    f"{row['Persen_Ditolak (%)']}%",
                ),
                tags=("total_row",) if is_tot else (),
            )

        # Rincian penolakan & Analisis Duplikat
        rej_map = res.get("rejection_breakdown", {})
        for code, lbl in self._rej_labels.items():
            lbl.configure(text=_fmt_num(rej_map.get(code, 0)))

        ds = res.get("dedup_summary") or {}
        if res.get("dedup_enabled", True):
            self.lbl_dedup_summary.configure(
                text=(
                    f"Analisis Duplikat ({DEDUP_SCOPES.get(res.get('dedup_scope', 'per_folder'), 'Per folder')}): "
                    f"{_fmt_num(ds.get('total_duplikat', 0))} dibuang ({ds.get('persen_duplikat', 0)}%)  |  "
                    f"Eksak MD5: {_fmt_num(ds.get('duplikat_md5', 0))}  |  "
                    f"Mirip dHash: {_fmt_num(ds.get('duplikat_dhash', 0))}  |  "
                    f"Hemat: {ds.get('hemat_mb', 0):.2f} MB"
                )
            )
        else:
            self.lbl_dedup_summary.configure(text="Analisis Duplikat: Nonaktif (centang 'Buang foto duplikat' untuk mengaktifkan)")

        # Dropdown folder di tab audit
        self.cmb_folder.configure(values=["ALL"] + res.get("folders", []))
        self.var_filter_folder.set("ALL")

        # Banner hasil ekspor
        self._export_outputs = res.get("export_outputs")
        if self._export_outputs:
            files_created = [
                Path(p).name
                for key in ("output_zip", "before_zip", "reject_zip", "output_dir")
                for p in [self._export_outputs.get(key)]
                if p
            ]
            folder_loc = Path(
                self._export_outputs.get("output_zip")
                or self._export_outputs.get("output_dir")
                or self._export_outputs.get("report_dir")
                or ""
            ).parent
            self.lbl_export_info.configure(text=f"Tersimpan di {folder_loc}: {', '.join(files_created)}")
            self.frm_export_banner.pack(fill="x", pady=(0, 10), before=self.notebook)
        else:
            self.frm_export_banner.pack_forget()

        self._render_active_chart()
        self._render_zone_gallery()
        self._refresh_records(reset_page=True)
        self._refresh_history_list()

    # =========================================================================
    # RIWAYAT PENGOLAHAN PERSISTEN
    # =========================================================================
    def _restore_last_session(self) -> None:
        self._refresh_history_list()
        try:
            restored = self.manager.restore_latest_history()
            if restored:
                if restored.get("source_path"):
                    self.var_input.set(restored["source_path"])
                self.var_include_soft.set(bool(restored.get("include_soft_jelas", True)))
                self.var_rename_zone.set(bool(restored.get("rename_by_zone", True)))
                self.var_save_before.set(bool(restored.get("save_before_archive", True)))
                self.var_dedup.set(bool(restored.get("dedup_enabled", True)))
                self.var_dedup_scope.set(DEDUP_SCOPES.get(restored.get("dedup_scope", "per_folder"), DEDUP_SCOPES["per_folder"]))
                self._toggle_dedup_panel()
                self._load_results()
        except Exception:
            pass

    def _refresh_history_list(self) -> None:
        runs = self.manager.list_history(limit=100)
        self.lbl_hist_count.configure(text=f"{len(runs)} riwayat tersimpan")
        for iid in self.tree_history.get_children():
            self.tree_history.delete(iid)
        self._history_by_iid.clear()

        for run in runs:
            preset_short = run["preset"].split(" (")[0]
            ekspor_lbl = "Sudah ekspor" if run["exported"] else "Dry-run"
            iid = self.tree_history.insert(
                "",
                "end",
                values=(
                    run["created_at"],
                    run["dataset_name"],
                    preset_short,
                    _fmt_num(run["total_sebelum"]),
                    f"{_fmt_num(run['total_terambil'])} ({run['persen_terambil']}%)",
                    _fmt_num(run["total_ditolak"]),
                    ekspor_lbl,
                    run["source_path"],
                ),
            )
            self._history_by_iid[iid] = run

    def _get_selected_history(self) -> Optional[Dict[str, Any]]:
        sel = self.tree_history.selection()
        if not sel:
            return None
        return self._history_by_iid.get(sel[0])

    def _load_selected_history(self) -> None:
        item = self._get_selected_history()
        if not item:
            messagebox.showinfo("Pilih Riwayat", "Pilih salah satu baris riwayat terlebih dahulu.")
            return
        try:
            res = self.manager.load_from_history(item["run_id"])
            if not res:
                messagebox.showwarning("Riwayat Tidak Ditemukan", "Data riwayat tersebut sudah tidak tersedia di disk.")
                self._refresh_history_list()
                return
            if res.get("source_path"):
                self.var_input.set(res["source_path"])
            self.var_include_soft.set(bool(res.get("include_soft_jelas", True)))
            self.var_rename_zone.set(bool(res.get("rename_by_zone", True)))
            self.var_save_before.set(bool(res.get("save_before_archive", True)))
            self.var_dedup.set(bool(res.get("dedup_enabled", True)))
            self.var_dedup_scope.set(DEDUP_SCOPES.get(res.get("dedup_scope", "per_folder"), DEDUP_SCOPES["per_folder"]))
            self._toggle_dedup_panel()
            self._load_results()
            self.notebook.select(0)
        except Exception as exc:
            messagebox.showerror("Gagal Memuat Riwayat", str(exc))

    def _open_selected_history_output(self) -> None:
        item = self._get_selected_history()
        if not item:
            messagebox.showinfo("Pilih Riwayat", "Pilih baris riwayat terlebih dahulu.")
            return
        outputs = item.get("export_outputs") or {}
        target = outputs.get("report_dir") or outputs.get("output_zip") or outputs.get("output_dir")
        if not target or not Path(target).exists():
            messagebox.showinfo("Belum Diekspor", "Riwayat ini belum memiliki folder output/laporan yang tersimpan di disk.")
            return
        open_in_explorer(Path(target))

    def _delete_selected_history(self) -> None:
        item = self._get_selected_history()
        if not item:
            messagebox.showinfo("Pilih Riwayat", "Pilih baris riwayat yang ingin dihapus.")
            return
        if not messagebox.askyesno("Hapus Riwayat", f"Hapus riwayat '{item['dataset_name']}' ({item['created_at']})?"):
            return
        self.manager.delete_history(item["run_id"])
        self._refresh_history_list()

    def _clear_all_history(self) -> None:
        if not messagebox.askyesno("Bersihkan Semua Riwayat", "Hapus seluruh riwayat pengolahan tersimpan? File dataset asli dan hasil ekspor Anda tidak akan terhapus."):
            return
        self.manager.clear_history()
        self._refresh_history_list()

    def _select_chart(self, key: str) -> None:
        self._active_chart_key = key
        for k, btn in self._chart_btns.items():
            btn.configure(style="ActiveTab.TButton" if k == key else "Outline.TButton")
        self._render_active_chart()

    def _get_active_chart_info(self) -> Optional[Dict[str, str]]:
        if not self._results:
            return None
        for ch in self._results.get("charts", []):
            if ch["key"] == self._active_chart_key:
                return ch
        charts = self._results.get("charts", [])
        return charts[0] if charts else None

    def _render_active_chart(self) -> None:
        info = self._get_active_chart_info()
        if not info:
            return
        chart_path = Path(info["path"])
        if not chart_path.exists():
            return
        self.lbl_chart_title.configure(text=info["title"])

        avail_w = max(480, self.frm_chart_holder.winfo_width() - 24)
        avail_h = max(300, self.frm_chart_holder.winfo_height() - 24)
        try:
            with Image.open(chart_path) as im:
                im = im.convert("RGB")
                im.thumbnail((avail_w, avail_h), Image.Resampling.LANCZOS)
                self._chart_photo = ImageTk.PhotoImage(im)
                self.lbl_chart_img.configure(image=self._chart_photo, text="")
        except Exception as exc:
            self.lbl_chart_img.configure(image="", text=f"Gagal memuat grafik: {exc}")

    def _zoom_current_chart(self) -> None:
        info = self._get_active_chart_info()
        if not info:
            return
        p = Path(info["path"])
        if p.exists():
            ImageInspectorDialog(self, p, info["title"])

    def _save_current_chart(self) -> None:
        info = self._get_active_chart_info()
        if not info:
            return
        src = Path(info["path"])
        if not src.exists():
            return
        dst = filedialog.asksaveasfilename(
            parent=self,
            title="Simpan Grafik PNG",
            initialfile=src.name,
            defaultextension=".png",
            filetypes=[("Gambar PNG", "*.png")],
        )
        if dst:
            shutil.copy2(src, dst)
            messagebox.showinfo("Grafik Tersimpan", f"Grafik disimpan ke:\n{dst}")

    def _select_zone(self, zone_key: str) -> None:
        self._active_zone = zone_key
        for k, btn in self._zone_btns.items():
            btn.configure(style="ActiveTab.TButton" if k == zone_key else "Outline.TButton")
        self.lbl_zone_desc.configure(text=ZONE_META[zone_key][1])
        self._render_zone_gallery()

    def _render_zone_gallery(self) -> None:
        for child in self.zone_inner.winfo_children():
            child.destroy()
        self._thumb_refs.clear()

        if not self._results:
            return
        items = self._results.get("zones", {}).get(self._active_zone, [])
        if not items:
            tk.Label(self.zone_inner, text="Tidak ada citra pada zona ini.", bg=PALETTE["bg"], fg=PALETTE["ink_muted"], font=FONTS["body"]).pack(pady=24)
            return

        cols = 4
        for c in range(cols):
            self.zone_inner.columnconfigure(c, weight=1, uniform="gal")

        for idx, item in enumerate(items):
            r, c = divmod(idx, cols)
            card = tk.Frame(self.zone_inner, bg=PALETTE["surface"], highlightbackground=PALETTE["border"], highlightthickness=1, cursor="hand2")
            card.grid(row=r, column=c, sticky="nsew", padx=5, pady=5)

            fp = self.manager.get_record_filepath(int(item["index"]))
            img_lbl = tk.Label(card, bg=PALETTE["surface_alt"], height=130)
            img_lbl.pack(fill="x")
            if fp and fp.exists():
                try:
                    with Image.open(fp) as im:
                        im = ImageOps.exif_transpose(im).convert("RGB")
                        im.thumbnail((220, 145), Image.Resampling.LANCZOS)
                        photo = ImageTk.PhotoImage(im)
                        self._thumb_refs.append(photo)
                        img_lbl.configure(image=photo, height=145)
                except Exception:
                    img_lbl.configure(text="FILE RUSAK", fg=PALETTE["danger"], height=7)

            meta = tk.Frame(card, bg=PALETTE["surface"], padx=8, pady=6)
            meta.pack(fill="x")
            short_nm = item["filename"] if len(item["filename"]) <= 24 else item["filename"][:21] + "..."
            tk.Label(meta, text=short_nm, bg=PALETTE["surface"], fg=PALETTE["ink"], font=FONTS["body_bold"], anchor="w").pack(fill="x")
            if item["status"] == "TOLAK_DUPLIKAT":
                dup_lbl = item.get("dup_type") or "DUPLIKAT"
                master_nm = Path(item.get("dup_of") or "").name
                short_m = master_nm if len(master_nm) <= 18 else master_nm[:15] + "..."
                tk.Label(
                    meta,
                    text=f"{dup_lbl} (d={item.get('dup_hamming', 0)}) | Skor: {item['quality_score']:.1f}",
                    bg=PALETTE["surface"],
                    fg="#4F46E5",
                    font=FONTS["small"],
                    anchor="w",
                ).pack(fill="x")
                tk.Label(
                    meta,
                    text=f"Sama dgn: {short_m}",
                    bg=PALETTE["surface"],
                    fg=PALETTE["ink_muted"],
                    font=FONTS["small"],
                    anchor="w",
                ).pack(fill="x")
            else:
                tk.Label(
                    meta,
                    text=f"Skor: {item['quality_score']:.1f} | pLap: {item['patch_lap_top25']:.0f}",
                    bg=PALETTE["surface"],
                    fg=PALETTE["ink_muted"],
                    font=FONTS["small"],
                    anchor="w",
                ).pack(fill="x")
                tk.Label(
                    meta,
                    text=f"Coh: {item['coherence']:.2f} | FFT: {item['fft_hf_ratio']:.3f} • {item['status'].replace('TOLAK_', '').replace('LOLOS_', '')}",
                    bg=PALETTE["surface"],
                    fg=PALETTE["primary"] if item["status"].startswith("LOLOS") else PALETTE["danger"],
                    font=FONTS["small"],
                    anchor="w",
                ).pack(fill="x")

            def _open_item(_e: Any, rec_item: Dict[str, Any] = item) -> None:
                path = self.manager.get_record_filepath(int(rec_item["index"]))
                if not path or not path.exists():
                    return
                desc = (
                    f"Status: {rec_item['status']}  |  Skor: {rec_item['quality_score']}  |  "
                    f"Resolusi: {rec_item['width']}x{rec_item['height']}\n"
                    f"pLap25: {rec_item['patch_lap_top25']}  |  Coherence: {rec_item['coherence']}  |  "
                    f"FFT HF: {rec_item['fft_hf_ratio']}\n"
                    f"Alasan: {rec_item['alasan']}"
                )
                ImageInspectorDialog(self, path, f"{rec_item['filename']} ({rec_item['folder_kelas']})", desc)

            for w in (card, img_lbl, meta, *meta.winfo_children()):
                w.bind("<Button-1>", _open_item)

    def _refresh_records(self, reset_page: bool = False) -> None:
        if not self._results:
            return
        if reset_page:
            self._record_page = 1

        sort_by, sort_dir = self._sort_map.get(self.var_sort.get(), ("quality_score", "asc"))
        data = self.manager.get_records_page(
            status=self.var_filter_status.get(),
            folder=self.var_filter_folder.get(),
            search=self.var_search.get(),
            sort_by=sort_by,
            sort_dir=sort_dir,
            page=self._record_page,
            page_size=50,
        )
        self._record_total_pages = data["total_pages"]
        self.lbl_rec_count.configure(text=f"{_fmt_num(data['total'])} citra ditemukan")
        self.lbl_page.configure(text=f"{data['page']} / {data['total_pages']}")
        self.btn_prev_page.configure(state="normal" if data["page"] > 1 else "disabled")
        self.btn_next_page.configure(state="normal" if data["page"] < data["total_pages"] else "disabled")

        for iid in self.tree_records.get_children():
            self.tree_records.delete(iid)
        self._current_rows_by_iid.clear()

        for row in data["rows"]:
            iid = self.tree_records.insert(
                "",
                "end",
                values=(
                    row["filename"],
                    row["folder_kelas"],
                    row["status"],
                    row["quality_score"],
                    row["patch_lap_top25"],
                    row["coherence"],
                    row["fft_hf_ratio"],
                    row["alasan"],
                ),
            )
            self._current_rows_by_iid[iid] = row

    def _prev_page(self) -> None:
        if self._record_page > 1:
            self._record_page -= 1
            self._refresh_records()

    def _next_page(self) -> None:
        if self._record_page < self._record_total_pages:
            self._record_page += 1
            self._refresh_records()

    def _on_record_double_click(self, _event: Any) -> None:
        sel = self.tree_records.selection()
        if not sel:
            return
        row = self._current_rows_by_iid.get(sel[0])
        if not row:
            return
        path = self.manager.get_record_filepath(int(row["index"]))
        if not path or not path.exists():
            return
        desc = (
            f"Status: {row['status']}  |  Skor: {row['quality_score']}  |  "
            f"Resolusi: {row['width']}x{row['height']} ({row['file_size_kb']} KB)\n"
            f"LapVar: {row['lap_var']}  |  Tenengrad: {row['tenengrad']}  |  pLap25: {row['patch_lap_top25']}  |  "
            f"cLap: {row.get('center_lap', 0)}  |  BackFocus: {row.get('back_focus_ratio', 0)}x\n"
            f"Coherence: {row['coherence']}  |  Lap/Ten: {row['lap_ten_ratio']}  |  FFT HF: {row['fft_hf_ratio']}\n"
            f"Alasan: {row['alasan']}"
        )
        ImageInspectorDialog(self, path, f"{row['filename']} ({row['folder_kelas']})", desc)

    def _open_exported_output(self) -> None:
        if not self._export_outputs:
            return
        target = self._export_outputs.get("output_zip") or self._export_outputs.get("output_dir")
        if target:
            open_in_explorer(Path(target))

    def _open_exported_report(self) -> None:
        if not self._export_outputs:
            return
        target = self._export_outputs.get("report_dir")
        if target:
            open_in_explorer(Path(target))

    def _on_close(self) -> None:
        if self.manager.is_running():
            if not messagebox.askyesno("Konfirmasi Keluar", "Masih ada proses yang sedang berjalan. Hentikan dan keluar?"):
                return
            self.manager.cancel()
        self.destroy()


def launch_desktop_app(cache_root: Path) -> None:
    """Jalankan aplikasi desktop native."""
    enable_dpi_awareness()
    app = FilterCitraApp(cache_root=cache_root)
    app.mainloop()
