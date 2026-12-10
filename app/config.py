"""Konfigurasi preset filter ketajaman dan konstanta aplikasi."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, Any

MODE_SELEKSI = "AMBIL_SEMUA"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
ARCHIVE_EXTS = {".zip", ".rar", ".7z"}
PASS_STATUSES = {"LOLOS_TAJAM", "LOLOS_SOFT_JELAS"}


def get_pass_statuses(include_soft_jelas: bool = True) -> set[str]:
    """Kembalikan himpunan status yang dianggap terambil sesuai opsi Soft Jelas."""
    return {"LOLOS_TAJAM", "LOLOS_SOFT_JELAS"} if include_soft_jelas else {"LOLOS_TAJAM"}

EXPORT_FORMATS = {
    "zip": "Hanya ZIP (Tercepat)",
    "both": "ZIP + Folder",
    "folder": "Hanya Folder",
}

DEDUP_SCOPES = {
    "per_folder": "Per folder/kelas",
    "global": "Lintas seluruh folder",
}

PRESETS: Dict[str, Dict[str, float]] = {
    "Toleran (Rekomendasi - Soft Tetap Ambil)": {
        "max_coherence": 0.65,
        "extreme_coherence": 0.76,
        "motion_ratio_guard": 0.045,
        "motion_fft_guard": 0.080,
        "sharp_vein_center_lap": 55.0,
        "sharp_vein_ratio": 0.022,
        "min_tenengrad": 350.0,
        "min_patch_tenengrad": 900.0,
        "min_patch_lap": 22.0,
        "min_center_lap": 12.0,
        "back_focus_max_center_lap": 18.0,
        "max_back_focus_ratio": 8.0,
        "min_fft_hf": 0.015,
        "min_ratio": 0.0045,
        "sharp_patch_lap": 150.0,
        "sharp_patch_ten": 5000.0,
        "sharp_fft_hf": 0.080,
        "min_dim": 64,
        "min_brightness": 15.0,
        "max_brightness": 245.0,
        "min_contrast": 10.0,
    },
    "Sedang": {
        "max_coherence": 0.60,
        "extreme_coherence": 0.72,
        "motion_ratio_guard": 0.050,
        "motion_fft_guard": 0.090,
        "sharp_vein_center_lap": 85.0,
        "sharp_vein_ratio": 0.028,
        "min_tenengrad": 600.0,
        "min_patch_tenengrad": 1800.0,
        "min_patch_lap": 45.0,
        "min_center_lap": 20.0,
        "back_focus_max_center_lap": 26.0,
        "max_back_focus_ratio": 6.0,
        "min_fft_hf": 0.030,
        "min_ratio": 0.0080,
        "sharp_patch_lap": 200.0,
        "sharp_patch_ten": 7000.0,
        "sharp_fft_hf": 0.100,
        "min_dim": 96,
        "min_brightness": 18.0,
        "max_brightness": 242.0,
        "min_contrast": 12.0,
    },
    "Ketat": {
        "max_coherence": 0.55,
        "extreme_coherence": 0.68,
        "motion_ratio_guard": 0.055,
        "motion_fft_guard": 0.110,
        "sharp_vein_center_lap": 120.0,
        "sharp_vein_ratio": 0.034,
        "min_tenengrad": 1200.0,
        "min_patch_tenengrad": 3500.0,
        "min_patch_lap": 90.0,
        "min_center_lap": 35.0,
        "back_focus_max_center_lap": 40.0,
        "max_back_focus_ratio": 4.5,
        "min_fft_hf": 0.060,
        "min_ratio": 0.0150,
        "sharp_patch_lap": 280.0,
        "sharp_patch_ten": 10000.0,
        "sharp_fft_hf": 0.140,
        "min_dim": 128,
        "min_brightness": 22.0,
        "max_brightness": 238.0,
        "min_contrast": 15.0,
    },
}

DEFAULT_PRESET = "Toleran (Rekomendasi - Soft Tetap Ambil)"


@dataclass
class RunSettings:
    input_source: str
    output_base_dir: str = ""
    reextract_zip: bool = False
    preset: str = DEFAULT_PRESET
    custom_max_coherence: float = 0.65
    custom_min_tenengrad: float = 350.0
    custom_min_patch_tenengrad: float = 900.0
    custom_min_patch_lap: float = 22.0
    custom_min_center_lap: float = 12.0
    custom_min_fft_hf: float = 0.015
    custom_min_ratio: float = 0.0045
    export_format: str = "zip"  # "zip" | "both" | "folder"
    include_soft_jelas: bool = True
    rename_by_zone: bool = True
    save_before_archive: bool = True
    dedup_enabled: bool = True
    dedup_scope: str = "per_folder"  # "per_folder" | "global"
    dhash_hamming: int = 2
    copy_original: bool = True
    resize_max: int = 0
    jpeg_quality: int = 92
    save_rejected: bool = True
    overwrite_output: bool = True
    workers: int = min(8, max(2, os.cpu_count() or 4))

    def build_filter_cfg(self) -> Dict[str, Any]:
        if self.preset == "Custom":
            cfg: Dict[str, Any] = dict(PRESETS[DEFAULT_PRESET])
            cfg.update(
                {
                    "max_coherence": float(self.custom_max_coherence),
                    "extreme_coherence": min(0.90, float(self.custom_max_coherence) + 0.11),
                    "min_tenengrad": float(self.custom_min_tenengrad),
                    "min_patch_tenengrad": float(self.custom_min_patch_tenengrad),
                    "min_patch_lap": float(self.custom_min_patch_lap),
                    "min_center_lap": float(self.custom_min_center_lap),
                    "back_focus_max_center_lap": max(18.0, float(self.custom_min_center_lap) * 1.5),
                    "min_fft_hf": float(self.custom_min_fft_hf),
                    "min_ratio": float(self.custom_min_ratio),
                }
            )
        else:
            cfg = dict(PRESETS.get(self.preset, PRESETS[DEFAULT_PRESET]))

        cfg["eval_max_side"] = 320
        cfg["dedup_enabled"] = bool(self.dedup_enabled)
        cfg["dedup_scope"] = str(self.dedup_scope)
        cfg["dhash_hamming"] = int(self.dhash_hamming)
        cfg["include_soft_jelas"] = bool(self.include_soft_jelas)
        return cfg
