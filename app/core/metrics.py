"""Mesin Deteksi Blur & Ketajaman Multi-Metrik (6 Metrik + Keputusan 3-Zona + Deduplikasi)."""

from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
from PIL import Image, ImageOps
from scipy.ndimage import convolve, sobel

from app.config import get_pass_statuses

LAP_KERNEL = np.array(
    [
        [0.0, 1.0, 0.0],
        [1.0, -4.0, 1.0],
        [0.0, 1.0, 0.0],
    ],
    dtype=np.float32,
)


@dataclass
class ImageAudit:
    filepath: str
    rel_path: str
    filename: str
    folder_kelas: str
    width: int = 0
    height: int = 0
    file_size_kb: float = 0.0
    md5: str = ""
    dhash: int = 0
    # Metrik pencahayaan, kontras & deteksi cutout latar putih
    brightness: float = 0.0
    contrast: float = 0.0
    white_bg_ratio: float = 0.0
    fg_ratio: float = 1.0
    fg_brightness: float = 0.0
    fg_contrast: float = 0.0
    fg_lap: float = 0.0
    is_white_bg_crop: bool = False
    # 7 Metrik ketajaman, fokus objek tengah & deteksi blur
    lap_var: float = 0.0
    tenengrad: float = 0.0
    patch_lap_top25: float = 0.0
    patch_ten_top25: float = 0.0
    center_lap: float = 0.0
    center_lap_max: float = 0.0
    center_ten: float = 0.0
    back_focus_ratio: float = 0.0
    coherence: float = 0.0
    lap_ten_ratio: float = 0.0
    fft_hf_ratio: float = 0.0
    # Skor gabungan (0-100) & Keputusan 3-Zona + Info Duplikat
    quality_score: float = 0.0
    status: str = "PENDING"
    alasan: str = ""
    dup_type: str = ""  # "" | "EKSAK_MD5" | "MIRIP_DHASH"
    dup_of: str = ""  # rel_path file tajam yang dipertahankan
    dup_hamming: int = -1


def compute_dhash(gray_pil: Image.Image, hash_size: int = 8) -> int:
    """Hitung 64-bit Perceptual Difference Hash (dHash) untuk deteksi near-duplicate."""
    small = gray_pil.resize((hash_size + 1, hash_size), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.int16)
    diff = arr[:, 1:] > arr[:, :-1]
    bits = 0
    for bit in diff.flatten():
        bits = (bits << 1) | int(bit)
    return bits


def compute_quality_score(
    patch_lap: float,
    patch_ten: float,
    fft_hf: float,
    coherence: float,
    lap_ten_ratio: float,
    center_lap: float = 0.0,
    back_focus_ratio: float = 0.0,
    is_sharp_veins: bool = False,
    is_white_bg_crop: bool = False,
) -> float:
    """Skor kualitas gabungan 0..100 untuk perangkingan & grafik distribusi."""
    eff_lap = (
        min(patch_lap, center_lap * 2.5)
        if (not is_white_bg_crop and center_lap > 0.0 and back_focus_ratio > 6.0)
        else patch_lap
    )
    s_lap = min(math.log1p(max(eff_lap, 0.0)) / math.log1p(2500.0), 1.0)
    s_ten = min(math.log1p(max(patch_ten, 0.0)) / math.log1p(45000.0), 1.0)
    s_fft = min(max(fft_hf, 0.0) / 0.30, 1.0)
    s_rat = min(max(lap_ten_ratio, 0.0) / 0.045, 1.0)
    coh_penalty = 0.0 if is_sharp_veins else max(0.0, (coherence - 0.55) / 0.45) * 0.35
    bf_penalty = (
        min(0.35, max(0.0, (back_focus_ratio - 6.0) / 25.0) * 0.35)
        if (not is_white_bg_crop and center_lap < 25.0)
        else 0.0
    )
    raw = (0.30 * s_lap + 0.25 * s_ten + 0.30 * s_fft + 0.15 * s_rat) - coh_penalty - bf_penalty
    return round(max(0.0, min(1.0, raw)) * 100.0, 2)


def judge_image(rec: ImageAudit, cfg: dict) -> Tuple[str, str]:
    """Keputusan 3-Zona: TOLAK_* vs LOLOS_SOFT_JELAS vs LOLOS_TAJAM."""
    short_side = min(rec.width, rec.height)
    if short_side < cfg["min_dim"]:
        return (
            "TOLAK_RESOLUSI",
            f"Resolusi terlalu kecil ({rec.width}x{rec.height} < {int(cfg['min_dim'])}px)",
        )

    # 0) Evaluasi pencahayaan (toleran untuk foto crop berlatar putih bersih)
    if rec.is_white_bg_crop:
        if rec.fg_ratio < 0.015 or rec.fg_brightness < cfg["min_brightness"] or (
            rec.fg_contrast < 6.0 and rec.contrast < cfg["min_contrast"]
        ):
            return (
                "TOLAK_PENCAHAYAAN",
                f"Objek pada latar putih terlalu gelap/polos (fg_bright={rec.fg_brightness:.1f}, fg_ratio={rec.fg_ratio:.3f})",
            )
    elif (
        rec.brightness < cfg["min_brightness"]
        or rec.brightness > cfg["max_brightness"]
        or rec.contrast < cfg["min_contrast"]
    ):
        return (
            "TOLAK_PENCAHAYAAN",
            f"Terlalu gelap/silau/polos (bright={rec.brightness:.1f}, std={rec.contrast:.1f})",
        )

    # 1) Motion Blur / Sapuan Searah (dengan Sharp Parallel-Vein Guard untuk daun padi bertulang sejajar!)
    eff_subject_lap = max(rec.center_lap, rec.fg_lap) if rec.is_white_bg_crop else rec.center_lap
    sharp_vein_lap = float(cfg.get("sharp_vein_center_lap", 55.0))
    sharp_vein_rat = float(cfg.get("sharp_vein_ratio", 0.022))
    is_sharp_parallel_veins = (
        eff_subject_lap >= sharp_vein_lap
        and rec.lap_ten_ratio >= sharp_vein_rat
        and rec.patch_lap_top25 >= cfg["min_patch_lap"] * 2.5
    )

    if not is_sharp_parallel_veins:
        is_extreme_motion = rec.coherence > cfg["extreme_coherence"] and (
            rec.lap_ten_ratio < cfg["motion_ratio_guard"]
            or eff_subject_lap < sharp_vein_lap
        )
        is_guarded_motion = (
            rec.coherence > cfg["max_coherence"]
            and rec.lap_ten_ratio < cfg["motion_ratio_guard"]
            and rec.fft_hf_ratio < cfg["motion_fft_guard"]
        )
        if is_extreme_motion or is_guarded_motion:
            return (
                "TOLAK_MOTION_BLUR",
                f"Motion blur / searah (coh={rec.coherence:.2f}, ratio={rec.lap_ten_ratio:.4f}, fft={rec.fft_hf_ratio:.3f})",
            )

    # 2) Tersapu / Smeared menyeluruh
    if rec.lap_ten_ratio < cfg["min_ratio"] and rec.patch_lap_top25 < cfg["min_patch_lap"] * 2.0:
        return (
            "TOLAK_MOTION_BLUR",
            f"Citra tersapu/smeared (ratio={rec.lap_ten_ratio:.4f}, patch_lap={rec.patch_lap_top25:.1f})",
        )

    # 3) Defocus / Blur Parah Total
    if rec.tenengrad < cfg["min_tenengrad"] and rec.patch_ten_top25 < cfg["min_patch_tenengrad"]:
        return (
            "TOLAK_BLUR_PARAH",
            f"Blur parah/buram (ten={rec.tenengrad:.0f}, patch_ten={rec.patch_ten_top25:.0f})",
        )

    if rec.patch_lap_top25 < cfg["min_patch_lap"] and rec.fft_hf_ratio < cfg["min_fft_hf"]:
        return (
            "TOLAK_BLUR_PARAH",
            f"Out-of-focus berat (patch_lap={rec.patch_lap_top25:.1f}, fft_hf={rec.fft_hf_ratio:.4f})",
        )

    if rec.fft_hf_ratio < cfg["min_fft_hf"] * 0.45 and rec.patch_lap_top25 < cfg["min_patch_lap"] * 2.2:
        return (
            "TOLAK_BLUR_PARAH",
            f"Spektrum detail sangat rendah (fft_hf={rec.fft_hf_ratio:.4f}, patch_lap={rec.patch_lap_top25:.1f})",
        )

    # 3b) Fokus Meleset ke Latar Belakang (Back-Focus) atau Objek Tengah Buram Parah
    min_center_lap = float(cfg.get("min_center_lap", 12.0))
    bf_max_center = float(cfg.get("back_focus_max_center_lap", 18.0))
    max_bf_ratio = float(cfg.get("max_back_focus_ratio", 8.0))

    if not rec.is_white_bg_crop:
        if rec.center_lap < bf_max_center and rec.back_focus_ratio > max_bf_ratio:
            return (
                "TOLAK_BLUR_PARAH",
                f"Fokus meleset ke latar / objek tengah blur (cLap={rec.center_lap:.1f}, rasio_latar={rec.back_focus_ratio:.1f}x)",
            )
        if rec.center_lap < min_center_lap and rec.center_lap_max < min_center_lap * 1.8:
            return (
                "TOLAK_BLUR_PARAH",
                f"Objek tengah buram/out-of-focus (cLap={rec.center_lap:.1f}, cLapMax={rec.center_lap_max:.1f})",
            )
    else:
        if rec.fg_lap < min_center_lap and rec.patch_lap_top25 < cfg["min_patch_lap"] * 1.5:
            return (
                "TOLAK_BLUR_PARAH",
                f"Objek daun pada latar putih buram (fgLap={rec.fg_lap:.1f}, pLap={rec.patch_lap_top25:.1f})",
            )

    # 4) LOLOS: pisahkan TAJAM vs SOFT_JELAS
    is_sharp_standard = (
        rec.patch_lap_top25 >= cfg["sharp_patch_lap"]
        and rec.patch_ten_top25 >= cfg["sharp_patch_ten"]
        and rec.fft_hf_ratio >= cfg["sharp_fft_hf"]
        and (is_sharp_parallel_veins or rec.coherence <= cfg["max_coherence"] - 0.08)
        and eff_subject_lap >= min_center_lap * 2.0
    )
    is_sharp_bokeh_or_crop = (
        rec.patch_lap_top25 >= cfg["sharp_patch_lap"] * 1.5
        and eff_subject_lap >= cfg["sharp_patch_lap"]
        and rec.lap_ten_ratio >= 0.030
    )
    if is_sharp_standard or is_sharp_bokeh_or_crop:
        return "LOLOS_TAJAM", "Tajam & jelas"
    return "LOLOS_SOFT_JELAS", "Agak soft/bokeh namun masih jelas dilihat (Tetap Terambil)"


def evaluate_single_image(item: Tuple[Path, str], root_dir: Path, cfg: dict) -> ImageAudit:
    """Evaluasi 1 citra secara lengkap & thread-safe dengan 6 metrik fusi."""
    path, folder_kelas = item
    rel_path = path.relative_to(root_dir).as_posix()
    rec = ImageAudit(
        filepath=str(path),
        rel_path=rel_path,
        filename=path.name,
        folder_kelas=folder_kelas,
    )

    try:
        raw_bytes = path.read_bytes()
        rec.file_size_kb = round(len(raw_bytes) / 1024.0, 2)
        if cfg["dedup_enabled"]:
            rec.md5 = hashlib.md5(raw_bytes).hexdigest()
    except Exception as exc:
        rec.status = "TOLAK_RUSAK"
        rec.alasan = f"Gagal baca file: {exc}"
        return rec

    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            im.load()
            w, h = im.size
            rec.width, rec.height = w, h
            # Komposit PNG transparan di atas latar putih agar objek crop tidak berubah jadi hitam
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                white_bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                gray = Image.alpha_composite(white_bg, rgba).convert("L")
            else:
                gray = im.convert("L")

            if cfg["dedup_enabled"]:
                rec.dhash = compute_dhash(gray, hash_size=8)

            # Resize proporsional (aspect-preserving)
            max_side = int(cfg["eval_max_side"])
            scale = max_side / max(w, h, 1)
            nw = max(32, int(round(w * scale)))
            nh = max(32, int(round(h * scale)))
            arr = np.asarray(gray.resize((nw, nh), Image.Resampling.BILINEAR), dtype=np.float32)

            rec.brightness = float(np.mean(arr))
            rec.contrast = float(np.std(arr))

            # Deteksi citra crop / studio berlatar putih bersih
            rec.white_bg_ratio = float(np.mean(arr >= 240.0))
            fg_mask = arr < 236.0
            rec.fg_ratio = float(np.mean(fg_mask))
            if rec.fg_ratio >= 0.005:
                fg_vals = arr[fg_mask]
                rec.fg_brightness = float(np.mean(fg_vals))
                rec.fg_contrast = float(np.std(fg_vals))
            else:
                rec.fg_brightness = rec.brightness
                rec.fg_contrast = rec.contrast
            rec.is_white_bg_crop = (
                rec.white_bg_ratio >= 0.25
                and rec.fg_ratio >= 0.015
                and 12.0 <= rec.fg_brightness <= 228.0
            )

            # 1) Global Variance of Laplacian (+ Laplacian khusus foreground untuk crop latar putih)
            lap = convolve(arr, LAP_KERNEL, mode="reflect")
            rec.lap_var = float(np.var(lap))
            rec.fg_lap = float(np.var(lap[fg_mask])) if rec.fg_ratio >= 0.015 else 0.0

            # 2) Global Tenengrad (Sobel) & Structure Tensor Coherence
            gx = sobel(arr, axis=1)
            gy = sobel(arr, axis=0)
            g2 = gx * gx + gy * gy
            rec.tenengrad = float(np.mean(g2))

            jxx = float(np.mean(gx * gx))
            jyy = float(np.mean(gy * gy))
            jxy = float(np.mean(gx * gy))
            tr = jxx + jyy
            disc = float(np.sqrt(max((jxx - jyy) ** 2 / 4.0 + jxy**2, 0.0)))
            rec.coherence = float((2.0 * disc) / (tr + 1e-9))
            rec.lap_ten_ratio = float(rec.lap_var / (rec.tenengrad + 1e-9))

            # 3) ROI Patch Sharpness Top-25% + Center-Subject ROI vs Border (Grid 4x4)
            ph, pw = max(8, nh // 4), max(8, nw // 4)
            p_laps: List[float] = []
            p_tens: List[float] = []
            center_laps: List[float] = []
            center_tens: List[float] = []
            border_laps: List[float] = []
            for r in range(4):
                r0 = r * ph
                r1 = nh if r == 3 else (r + 1) * ph
                for c in range(4):
                    c0 = c * pw
                    c1 = nw if c == 3 else (c + 1) * pw
                    v_lap = float(np.var(lap[r0:r1, c0:c1]))
                    v_ten = float(np.mean(g2[r0:r1, c0:c1]))
                    p_laps.append(v_lap)
                    p_tens.append(v_ten)
                    if r in (1, 2) and c in (1, 2):
                        center_laps.append(v_lap)
                        center_tens.append(v_ten)
                    else:
                        border_laps.append(v_lap)
            p_laps.sort(reverse=True)
            p_tens.sort(reverse=True)
            border_laps.sort(reverse=True)
            rec.patch_lap_top25 = float(np.mean(p_laps[:4]))
            rec.patch_ten_top25 = float(np.mean(p_tens[:4]))
            rec.center_lap = float(np.mean(center_laps))
            rec.center_lap_max = float(max(center_laps))
            rec.center_ten = float(np.mean(center_tens))
            border_top4 = float(np.mean(border_laps[:4]))
            rec.back_focus_ratio = float(border_top4 / (rec.center_lap + 1e-6))

            # 4) 2D FFT High-Frequency Energy Ratio (Hann window)
            win = np.outer(np.hanning(nh), np.hanning(nw)).astype(np.float32)
            fft2 = np.fft.fftshift(np.fft.fft2((arr - rec.brightness) * win))
            mag2 = np.abs(fft2) ** 2
            cy, cx = nh // 2, nw // 2
            yy, xx = np.ogrid[:nh, :nw]
            rad = np.sqrt(((yy - cy) / (nh / 2.0)) ** 2 + ((xx - cx) / (nw / 2.0)) ** 2)
            tot_e = float(np.sum(mag2)) + 1e-9
            rec.fft_hf_ratio = float(np.sum(mag2[rad > 0.15]) / tot_e)

            # 5) Skor Kualitas Gabungan & Keputusan 3-Zona
            eff_sub_lap = max(rec.center_lap, rec.fg_lap) if rec.is_white_bg_crop else rec.center_lap
            is_veins = (
                eff_sub_lap >= float(cfg.get("sharp_vein_center_lap", 55.0))
                and rec.lap_ten_ratio >= float(cfg.get("sharp_vein_ratio", 0.022))
                and rec.patch_lap_top25 >= cfg["min_patch_lap"] * 2.5
            )
            rec.quality_score = compute_quality_score(
                rec.patch_lap_top25,
                rec.patch_ten_top25,
                rec.fft_hf_ratio,
                rec.coherence,
                rec.lap_ten_ratio,
                center_lap=rec.center_lap,
                back_focus_ratio=rec.back_focus_ratio,
                is_sharp_veins=is_veins,
                is_white_bg_crop=rec.is_white_bg_crop,
            )
            rec.status, rec.alasan = judge_image(rec, cfg)

    except Exception as exc:
        rec.status = "TOLAK_RUSAK"
        rec.alasan = f"Citra korup/tidak valid: {exc}"

    return rec


def apply_optional_deduplication(
    records: List[ImageAudit],
    hamming_thresh: int,
    include_soft_jelas: bool = True,
    scope: str = "per_folder",
) -> None:
    """Buang duplikat eksak (MD5) & near-duplicate visual (dHash) sambil mempertahankan versi tertajam."""
    pass_statuses = get_pass_statuses(include_soft_jelas)
    candidates = [r for r in records if r.status in pass_statuses]
    candidates.sort(key=lambda x: (-x.quality_score, x.rel_path))

    seen_md5_by_group: Dict[str, Dict[str, str]] = {}
    buckets_by_group: Dict[str, List[Dict[int, List[Tuple[int, str]]]]] = {}
    all_hashes_by_group: Dict[str, List[Tuple[int, str]]] = {}

    for r in candidates:
        g = "__GLOBAL__" if scope == "global" else r.folder_kelas
        seen_md5 = seen_md5_by_group.setdefault(g, {})
        if r.md5 and r.md5 in seen_md5:
            master_rel = seen_md5[r.md5]
            r.status = "TOLAK_DUPLIKAT"
            r.dup_type = "EKSAK_MD5"
            r.dup_of = master_rel
            r.dup_hamming = 0
            r.alasan = f"Duplikat eksak MD5 dari {Path(master_rel).name}"
            continue

        buckets = buckets_by_group.setdefault(g, [{}, {}, {}, {}])
        all_hashes = all_hashes_by_group.setdefault(g, [])
        h = r.dhash
        matched_master: str = ""
        matched_dist: int = -1

        if hamming_thresh >= 0:
            if hamming_thresh <= 3:
                bands = [(h >> (16 * b)) & 0xFFFF for b in range(4)]
                checked: set[str] = set()
                for b in range(4):
                    for existing_h, existing_rel in buckets[b].get(bands[b], []):
                        if existing_rel in checked:
                            continue
                        checked.add(existing_rel)
                        dist = (h ^ existing_h).bit_count()
                        if dist <= hamming_thresh:
                            matched_master = existing_rel
                            matched_dist = dist
                            break
                    if matched_master:
                        break
            else:
                for existing_h, existing_rel in all_hashes:
                    dist = (h ^ existing_h).bit_count()
                    if dist <= hamming_thresh:
                        matched_master = existing_rel
                        matched_dist = dist
                        break

        if matched_master:
            r.status = "TOLAK_DUPLIKAT"
            r.dup_type = "MIRIP_DHASH"
            r.dup_of = matched_master
            r.dup_hamming = matched_dist
            r.alasan = f"Near-duplicate dHash (dist={matched_dist}) dari {Path(matched_master).name}"
            continue

        if r.md5:
            seen_md5[r.md5] = r.rel_path
        all_hashes.append((h, r.rel_path))
        for b in range(4):
            key = (h >> (16 * b)) & 0xFFFF
            buckets[b].setdefault(key, []).append((h, r.rel_path))


def build_audit_and_summary(
    records: List[ImageAudit],
    include_soft_jelas: bool = True,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Bangun DataFrame detail audit dan ringkasan per folder/kelas sesuai opsi Soft Jelas."""
    pass_statuses = get_pass_statuses(include_soft_jelas)
    df_audit = pd.DataFrame([asdict(r) for r in records])
    summary_rows = []

    for folder, grp in df_audit.groupby("folder_kelas", sort=True):
        n_tot = len(grp)
        n_tajam = int((grp["status"] == "LOLOS_TAJAM").sum())
        n_soft = int((grp["status"] == "LOLOS_SOFT_JELAS").sum())
        n_lolos = n_tajam + n_soft if include_soft_jelas else n_tajam
        n_blur = int((grp["status"] == "TOLAK_BLUR_PARAH").sum())
        n_motion = int((grp["status"] == "TOLAK_MOTION_BLUR").sum())
        n_cahaya = int((grp["status"] == "TOLAK_PENCAHAYAAN").sum())
        n_res = int((grp["status"] == "TOLAK_RESOLUSI").sum())
        n_dup = int((grp["status"] == "TOLAK_DUPLIKAT").sum())
        n_dup_md5 = int(((grp["status"] == "TOLAK_DUPLIKAT") & (grp["dup_type"] == "EKSAK_MD5")).sum())
        n_dup_dhash = int(((grp["status"] == "TOLAK_DUPLIKAT") & (grp["dup_type"] == "MIRIP_DHASH")).sum())
        n_rusak = int((grp["status"] == "TOLAK_RUSAK").sum())
        n_tolak = n_tot - n_lolos
        valid_all = grp[grp["status"] != "TOLAK_RUSAK"]
        valid_pass = grp[grp["status"].isin(pass_statuses)]
        dup_saved_kb = float(grp.loc[grp["status"] == "TOLAK_DUPLIKAT", "file_size_kb"].sum())
        summary_rows.append(
            {
                "Folder_Kelas": folder,
                "Sebelum": n_tot,
                "Lolos_Tajam": n_tajam,
                "Lolos_Soft_Jelas": n_soft,
                "Total_Terambil": n_lolos,
                "Persen_Terambil": round(n_lolos * 100.0 / max(n_tot, 1), 1),
                "Tolak_Blur_Parah": n_blur,
                "Tolak_Motion_Blur": n_motion,
                "Tolak_Cahaya": n_cahaya,
                "Tolak_Resolusi": n_res,
                "Tolak_Duplikat": n_dup,
                "Duplikat_MD5": n_dup_md5,
                "Duplikat_dHash": n_dup_dhash,
                "Hemat_Duplikat_MB": round(dup_saved_kb / 1024.0, 2),
                "Tolak_Rusak": n_rusak,
                "Total_Ditolak": n_tolak,
                "Skor_Sebelum": round(float(valid_all["quality_score"].mean()), 1) if len(valid_all) else 0.0,
                "Skor_Sesudah": round(float(valid_pass["quality_score"].mean()), 1) if len(valid_pass) else 0.0,
            }
        )

    df_summary = pd.DataFrame(summary_rows)
    return df_audit, df_summary
