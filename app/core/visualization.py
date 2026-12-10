"""Generator 5 grafik diagnostik dan 3-zona contact sheet beresolusi tinggi."""

from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import Dict, List, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from PIL import Image, ImageOps

from app.config import PASS_STATUSES, get_pass_statuses
from app.core.metrics import ImageAudit

_PLOT_LOCK = threading.Lock()


def build_before_after_table(df_s: pd.DataFrame) -> pd.DataFrame:
    """Bangun tabel ringkas Sebelum vs Sesudah beserta duplikat & persentase + baris TOTAL."""
    dup_col = df_s["Tolak_Duplikat"] if "Tolak_Duplikat" in df_s.columns else 0
    tbl = pd.DataFrame(
        {
            "Folder_Kelas": df_s["Folder_Kelas"],
            "Data_Sebelum": df_s["Sebelum"],
            "Data_Sesudah (Terambil)": df_s["Total_Terambil"],
            "Tajam": df_s["Lolos_Tajam"],
            "Soft_Terambil": df_s["Lolos_Soft_Jelas"],
            "Duplikat": dup_col,
            "Ditolak": df_s["Total_Ditolak"],
            "Persen_Terambil (%)": df_s["Persen_Terambil"],
            "Persen_Ditolak (%)": (100.0 - df_s["Persen_Terambil"]).round(1),
        }
    )
    tot_seb = int(tbl["Data_Sebelum"].sum())
    tot_ses = int(tbl["Data_Sesudah (Terambil)"].sum())
    tot_tjm = int(tbl["Tajam"].sum())
    tot_sft = int(tbl["Soft_Terambil"].sum())
    tot_dup = int(tbl["Duplikat"].sum())
    tot_tlk = int(tbl["Ditolak"].sum())
    pct_ok = round(tot_ses * 100.0 / max(tot_seb, 1), 1)
    pct_no = round(tot_tlk * 100.0 / max(tot_seb, 1), 1)

    total_row = pd.DataFrame(
        [
            {
                "Folder_Kelas": "TOTAL KESELURUHAN",
                "Data_Sebelum": tot_seb,
                "Data_Sesudah (Terambil)": tot_ses,
                "Tajam": tot_tjm,
                "Soft_Terambil": tot_sft,
                "Duplikat": tot_dup,
                "Ditolak": tot_tlk,
                "Persen_Terambil (%)": pct_ok,
                "Persen_Ditolak (%)": pct_no,
            }
        ]
    )
    return pd.concat([tbl, total_row], ignore_index=True)


def generate_all_charts(
    df_a: pd.DataFrame,
    df_s: pd.DataFrame,
    cfg: dict,
    save_dir: Path,
    include_soft_jelas: Optional[bool] = None,
) -> Dict[str, Path]:
    """Hasilkan 5 grafik diagnostik PNG dan kembalikan peta nama -> path file."""
    save_dir.mkdir(parents=True, exist_ok=True)
    saved: Dict[str, Path] = {}
    if include_soft_jelas is None:
        include_soft_jelas = bool(cfg.get("include_soft_jelas", True))
    pass_statuses = get_pass_statuses(include_soft_jelas)

    with _PLOT_LOCK:
        plt.rcParams.update(
            {
                "font.size": 10,
                "axes.spines.top": False,
                "axes.spines.right": False,
                "axes.grid": True,
                "grid.alpha": 0.25,
                "figure.facecolor": "#FFFFFF",
                "axes.facecolor": "#FFFFFF",
            }
        )

        tot_seb = int(df_s["Sebelum"].sum())
        tot_tajam = int(df_s["Lolos_Tajam"].sum())
        tot_soft = int(df_s["Lolos_Soft_Jelas"].sum())
        tot_ses = int(df_s["Total_Terambil"].sum())
        tot_tlk = tot_seb - tot_ses
        pct_ses = tot_ses * 100.0 / max(tot_seb, 1)
        pct_tlk = tot_tlk * 100.0 / max(tot_seb, 1)
        pct_tajam = tot_tajam * 100.0 / max(tot_seb, 1)
        pct_soft = tot_soft * 100.0 / max(tot_seb, 1)

        # 1) Ringkasan Total Sebelum vs Sesudah (Bar + Donut)
        p1 = save_dir / "grafik_01_ringkasan_total_persentase.png"
        fig, (ax_bar, ax_pie) = plt.subplots(
            1, 2, figsize=(13.2, 5.2), dpi=150, gridspec_kw={"width_ratios": [1.15, 1.0]}
        )
        cats = ["Data Sebelum\n(Awal)", "Data Sesudah\n(Terambil)", "Data Ditolak\n(Blur/Rusak)"]
        vals = [tot_seb, tot_ses, tot_tlk]
        pcts = [100.0, pct_ses, pct_tlk]
        cols = ["#64748B", "#157A4B", "#C8322B"]
        bars = ax_bar.bar(cats, vals, color=cols, width=0.52, edgecolor="white", linewidth=1.2)
        ax_bar.set_ylim(0, max(vals + [1]) * 1.24)
        ax_bar.set_ylabel("Jumlah Citra (File)", fontsize=10.5, fontweight="bold")
        ax_bar.set_title("Perbandingan Total Data Sebelum vs Sesudah", fontsize=12, fontweight="bold", pad=12)
        for bar, v, p in zip(bars, vals, pcts):
            ax_bar.annotate(
                f"{v:,}\n({p:.1f}%)",
                xy=(bar.get_x() + bar.get_width() / 2, v),
                xytext=(0, 6),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=10.5,
                fontweight="bold",
                color="#142219",
            )

        soft_lbl = (
            f"Terambil: Soft Jelas\n{tot_soft:,} ({pct_soft:.1f}%)"
            if include_soft_jelas
            else f"Soft (Tidak Diambil)\n{tot_soft:,} ({pct_soft:.1f}%)"
        )
        tot_tlk_nonsoft = tot_seb - tot_tajam - tot_soft
        pct_tlk_nonsoft = tot_tlk_nonsoft * 100.0 / max(tot_seb, 1)
        pie_vals, pie_labels, pie_colors = [], [], []
        for v, lbl, col in [
            (tot_tajam, f"Terambil: Tajam\n{tot_tajam:,} ({pct_tajam:.1f}%)", "#157A4B"),
            (tot_soft, soft_lbl, "#C47F00"),
            (tot_tlk_nonsoft, f"Ditolak Blur/Rusak\n{tot_tlk_nonsoft:,} ({pct_tlk_nonsoft:.1f}%)", "#C8322B"),
        ]:
            if v > 0:
                pie_vals.append(v)
                pie_labels.append(lbl)
                pie_colors.append(col)

        if pie_vals:
            ax_pie.pie(
                pie_vals,
                labels=pie_labels,
                colors=pie_colors,
                startangle=90,
                counterclock=False,
                wedgeprops={"width": 0.42, "edgecolor": "white", "linewidth": 2},
                textprops={"fontsize": 9.5, "fontweight": "bold"},
            )
            ax_pie.text(
                0,
                0,
                f"TERAMBIL\n{pct_ses:.1f}%\n({tot_ses:,}/{tot_seb:,})",
                ha="center",
                va="center",
                fontsize=11,
                fontweight="bold",
                color="#142219",
            )
        ax_pie.set_title("Persentase Komposisi Hasil Seleksi", fontsize=12, fontweight="bold", pad=12)
        fig.suptitle(
            "Ringkasan Seleksi Citra Blur (Mode: AMBIL SEMUA — Tanpa Penyeimbangan)",
            fontsize=13,
            fontweight="bold",
            y=0.98,
        )
        plt.tight_layout(rect=[0, 0, 1, 0.94])
        fig.savefig(p1, dpi=150)
        plt.close(fig)
        saved["grafik_01"] = p1

        # 2) Perbandingan per Folder / Kelas
        p2 = save_dir / "grafik_02_sebelum_vs_sesudah_per_kelas.png"
        n_cls = max(len(df_s), 1)
        fig_h = max(5.0, min(16.0, 0.72 * n_cls + 2.6))
        fig, ax = plt.subplots(figsize=(13, fig_h), dpi=150)
        y = np.arange(len(df_s))
        h_bar = 0.27
        labels = df_s["Folder_Kelas"].tolist()
        seb = df_s["Sebelum"].tolist()
        terambil = df_s["Total_Terambil"].tolist()
        ditolak = df_s["Total_Ditolak"].tolist()

        b1 = ax.barh(y - h_bar, seb, h_bar, label="Data Sebelum (100%)", color="#94A3B8")
        b2 = ax.barh(y, terambil, h_bar, label="Data Sesudah / Terambil (Tajam + Soft)", color="#157A4B")
        b3 = ax.barh(y + h_bar, ditolak, h_bar, label="Data Ditolak (Blur / Tidak Layak)", color="#C8322B")

        max_v = max(seb) if seb else 1
        for bar in b1:
            w = bar.get_width()
            ax.text(w + max_v * 0.01, bar.get_y() + bar.get_height() / 2, f"{int(w):,} (100%)", va="center", fontsize=8.2, color="#334155")
        for bar, s_val in zip(b2, seb):
            w = bar.get_width()
            pct = w * 100.0 / max(s_val, 1)
            ax.text(w + max_v * 0.01, bar.get_y() + bar.get_height() / 2, f"{int(w):,} ({pct:.1f}%)", va="center", fontsize=8.4, fontweight="bold", color="#157A4B")
        for bar, s_val in zip(b3, seb):
            w = bar.get_width()
            pct = w * 100.0 / max(s_val, 1)
            ax.text(w + max_v * 0.01, bar.get_y() + bar.get_height() / 2, f"{int(w):,} ({pct:.1f}%)", va="center", fontsize=8.2, color="#B91C1C")

        ax.set_yticks(y)
        ax.set_yticklabels(labels, fontweight="bold")
        ax.invert_yaxis()
        ax.set_xlim(0, max_v * 1.28)
        ax.set_xlabel("Jumlah Citra (File)", fontsize=10.5)
        ax.set_title(
            f"Data Sebelum vs Sesudah & Persentase per Folder/Kelas\n"
            f"Total Awal: {tot_seb:,} -> Terambil: {tot_ses:,} ({pct_ses:.1f}%) | Ditolak: {tot_tlk:,} ({pct_tlk:.1f}%)",
            fontsize=12,
            fontweight="bold",
            pad=12,
        )
        ax.legend(loc="lower right", frameon=True, facecolor="white")
        plt.tight_layout()
        fig.savefig(p2, dpi=150)
        plt.close(fig)
        saved["grafik_02"] = p2

        # 3) Rincian 3-Zona Status Seleksi
        p3 = save_dir / "grafik_03_komposisi_status_seleksi.png"
        fig, ax = plt.subplots(figsize=(11.5, 5.0), dpi=150)
        status_meta = [
            ("LOLOS_TAJAM", "Lolos: Tajam (Terambil)", "#157A4B"),
            ("LOLOS_SOFT_JELAS", "Lolos: Agak Soft Tapi Jelas (Terambil)", "#C47F00"),
            ("TOLAK_BLUR_PARAH", "Tolak: Blur Parah", "#C8322B"),
            ("TOLAK_MOTION_BLUR", "Tolak: Motion Blur / Tersapu", "#991B1B"),
            ("TOLAK_PENCAHAYAAN", "Tolak: Gelap / Silau / Polos", "#7C3AED"),
            ("TOLAK_RESOLUSI", "Tolak: Resolusi Kecil", "#DB2777"),
            ("TOLAK_DUPLIKAT", "Tolak: Duplikat", "#64748B"),
            ("TOLAK_RUSAK", "Tolak: File Rusak", "#1F2937"),
        ]
        st_labels, st_counts, st_colors = [], [], []
        for code, lbl, col in status_meta:
            cnt = int((df_a["status"] == code).sum())
            if cnt > 0 or code in ("LOLOS_TAJAM", "LOLOS_SOFT_JELAS", "TOLAK_BLUR_PARAH", "TOLAK_MOTION_BLUR"):
                st_labels.append(lbl)
                st_counts.append(cnt)
                st_colors.append(col)

        bars = ax.barh(st_labels, st_counts, color=st_colors, height=0.58)
        ax.invert_yaxis()
        m_cnt = max(st_counts) if st_counts else 1
        ax.set_xlim(0, max(m_cnt, 1) * 1.24)
        for bar in bars:
            w = bar.get_width()
            pct = w * 100.0 / max(len(df_a), 1)
            ax.text(w + max(m_cnt, 1) * 0.01, bar.get_y() + bar.get_height() / 2, f"{int(w):,} ({pct:.1f}%)", va="center", fontsize=9, fontweight="bold")
        ax.set_xlabel("Jumlah Citra (File)")
        ax.set_title("Rincian Status Seleksi 3-Zona (Jumlah & Persentase dari Total Awal)", fontsize=12, fontweight="bold", pad=12)
        plt.tight_layout()
        fig.savefig(p3, dpi=150)
        plt.close(fig)
        saved["grafik_03"] = p3

        # 4) Peta Sebaran Multi-Metrik Ketajaman Citra
        valid = df_a[df_a["status"] != "TOLAK_RUSAK"]
        if len(valid) > 0:
            p4 = save_dir / "grafik_04_peta_metrik_blur.png"
            fig, axes = plt.subplots(1, 2, figsize=(13.2, 5.2), dpi=150)
            groups_plot = [
                (valid[valid["status"] == "LOLOS_TAJAM"], "Lolos: Tajam", "#157A4B", "o", 0.55),
                (valid[valid["status"] == "LOLOS_SOFT_JELAS"], "Lolos: Soft Tapi Jelas", "#C47F00", "s", 0.65),
                (valid[valid["status"] == "TOLAK_BLUR_PARAH"], "Tolak: Blur Parah", "#C8322B", "x", 0.80),
                (valid[valid["status"] == "TOLAK_MOTION_BLUR"], "Tolak: Motion Blur", "#7F1D1D", "^", 0.80),
            ]
            for sub_df, lbl, col, mk, alp in groups_plot:
                if len(sub_df) == 0:
                    continue
                sample_df = sub_df.sample(min(len(sub_df), 2500), random_state=42)
                axes[0].scatter(
                    np.log1p(sample_df["patch_lap_top25"]),
                    sample_df["fft_hf_ratio"],
                    s=18,
                    alpha=alp,
                    color=col,
                    marker=mk,
                    label=f"{lbl} ({len(sub_df):,})",
                )
            axes[0].axvline(math.log1p(cfg["min_patch_lap"]), color="#111827", linestyle="--", lw=1.4, label=f"Batas pLap ({cfg['min_patch_lap']})")
            axes[0].axhline(cfg["min_fft_hf"], color="#111827", linestyle=":", lw=1.4, label=f"Batas FFT HF ({cfg['min_fft_hf']})")
            axes[0].set_xlabel("log(1 + ROI Patch Laplacian Top-25%)")
            axes[0].set_ylabel("2D FFT High-Frequency Energy Ratio")
            axes[0].set_title("Pemisahan Defocus Blur vs Soft/Tajam", fontweight="bold")
            axes[0].legend(fontsize=8, frameon=True, facecolor="white")

            for sub_df, lbl, col, mk, alp in groups_plot:
                if len(sub_df) == 0:
                    continue
                sample_df = sub_df.sample(min(len(sub_df), 2500), random_state=42)
                axes[1].scatter(
                    sample_df["coherence"],
                    np.clip(sample_df["lap_ten_ratio"], 0, 0.12),
                    s=18,
                    alpha=alp,
                    color=col,
                    marker=mk,
                    label=f"{lbl} ({len(sub_df):,})",
                )
            axes[1].axvline(cfg["max_coherence"], color="#111827", linestyle="--", lw=1.4, label=f"Batas Coherence ({cfg['max_coherence']})")
            axes[1].axhline(cfg["min_ratio"], color="#111827", linestyle=":", lw=1.4, label=f"Batas Rasio ({cfg['min_ratio']})")
            axes[1].set_xlabel("Koherensi Arah Structure Tensor (0 = isotropik, 1 = 1 arah)")
            axes[1].set_ylabel("Rasio Laplacian / Tenengrad (clip 0.12)")
            axes[1].set_title("Pemisahan Motion Blur / Tersapu", fontweight="bold")
            axes[1].legend(fontsize=8, frameon=True, facecolor="white")

            fig.suptitle("Peta Sebaran Multi-Metrik Ketajaman Citra", fontsize=13, fontweight="bold")
            plt.tight_layout()
            fig.savefig(p4, dpi=150)
            plt.close(fig)
            saved["grafik_04"] = p4

            # 5) Distribusi Skor Kualitas (0-100)
            p5 = save_dir / "grafik_05_distribusi_skor_kualitas.png"
            fig, ax = plt.subplots(figsize=(11.5, 4.8), dpi=150)
            pass_df = valid[valid["status"].isin(pass_statuses)]
            rej_df = valid[~valid["status"].isin(pass_statuses)]

            ax.hist(valid["quality_score"], bins=40, range=(0, 100), alpha=0.35, color="#94A3B8", label=f"Data Sebelum ({len(valid):,} | 100%)")
            ax.hist(pass_df["quality_score"], bins=40, range=(0, 100), alpha=0.65, color="#157A4B", label=f"Data Sesudah / Terambil ({len(pass_df):,} | {len(pass_df)*100/max(len(valid),1):.1f}%)")
            if len(rej_df) > 0:
                ax.hist(rej_df["quality_score"], bins=40, range=(0, 100), alpha=0.75, color="#C8322B", label=f"Ditolak ({len(rej_df):,} | {len(rej_df)*100/max(len(valid),1):.1f}%)")

            ax.set_xlabel("Skor Kualitas Gabungan (0 - 100)")
            ax.set_ylabel("Jumlah Citra")
            ax.set_title("Distribusi Skor Kualitas Citra Sebelum vs Sesudah Seleksi", fontsize=12.5, fontweight="bold")
            ax.legend(frameon=True, facecolor="white")
            plt.tight_layout()
            fig.savefig(p5, dpi=150)
            plt.close(fig)
            saved["grafik_05"] = p5

        # 6) Analisis Deduplikasi (Duplikat Eksak MD5 vs Near-Duplicate dHash)
        p6 = save_dir / "grafik_06_analisis_duplikat.png"
        n_cls_d = max(len(df_s), 1)
        fig_h6 = max(5.2, min(14.0, 0.55 * n_cls_d + 3.2))
        fig, (ax_l, ax_r) = plt.subplots(
            1, 2, figsize=(13.4, fig_h6), dpi=150, gridspec_kw={"width_ratios": [1.25, 1.0]}
        )

        dup_md5_col = df_s["Duplikat_MD5"].tolist() if "Duplikat_MD5" in df_s.columns else [0] * len(df_s)
        dup_dh_col = df_s["Duplikat_dHash"].tolist() if "Duplikat_dHash" in df_s.columns else [0] * len(df_s)
        tot_dup_md5 = int(sum(dup_md5_col))
        tot_dup_dh = int(sum(dup_dh_col))
        tot_dup_all = int(df_s["Tolak_Duplikat"].sum()) if "Tolak_Duplikat" in df_s.columns else (tot_dup_md5 + tot_dup_dh)
        saved_mb = float(df_s["Hemat_Duplikat_MB"].sum()) if "Hemat_Duplikat_MB" in df_s.columns else 0.0
        tot_other_rej = max(0, tot_tlk - tot_dup_all)

        y_d = np.arange(len(df_s))
        ax_l.barh(y_d, dup_md5_col, color="#4F46E5", height=0.56, label=f"Duplikat Eksak MD5 ({tot_dup_md5:,})")
        ax_l.barh(y_d, dup_dh_col, left=dup_md5_col, color="#D97706", height=0.56, label=f"Near-Duplicate dHash ({tot_dup_dh:,})")
        ax_l.set_yticks(y_d)
        ax_l.set_yticklabels(df_s["Folder_Kelas"].tolist(), fontweight="bold")
        ax_l.invert_yaxis()
        totals_per_cls = [a + b for a, b in zip(dup_md5_col, dup_dh_col)]
        max_d = max(totals_per_cls + [1])
        ax_l.set_xlim(0, max_d * 1.28)
        for idx_r, (t_d, s_tot) in enumerate(zip(totals_per_cls, df_s["Sebelum"].tolist())):
            pct_d = t_d * 100.0 / max(s_tot, 1)
            ax_l.text(t_d + max_d * 0.02, idx_r, f"{t_d:,} ({pct_d:.1f}%)", va="center", fontsize=8.5, fontweight="bold", color="#1E293B")
        ax_l.set_xlabel("Jumlah Citra Duplikat Dibuang")
        ax_l.set_title("Duplikat Dibuang per Folder/Kelas (MD5 vs dHash)", fontsize=11.5, fontweight="bold", pad=10)
        ax_l.legend(loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=2, frameon=True, facecolor="white", fontsize=8.5)

        d_vals, d_labels, d_cols = [], [], []
        for v, lbl, col in [
            (tot_ses, f"Unik Terambil\n{tot_ses:,} ({tot_ses*100/max(tot_seb,1):.1f}%)", "#157A4B"),
            (tot_dup_md5, f"Duplikat MD5\n{tot_dup_md5:,} ({tot_dup_md5*100/max(tot_seb,1):.1f}%)", "#4F46E5"),
            (tot_dup_dh, f"Duplikat dHash\n{tot_dup_dh:,} ({tot_dup_dh*100/max(tot_seb,1):.1f}%)", "#D97706"),
            (tot_other_rej, f"Ditolak Blur/Lainnya\n{tot_other_rej:,} ({tot_other_rej*100/max(tot_seb,1):.1f}%)", "#C8322B"),
        ]:
            if v > 0:
                d_vals.append(v)
                d_labels.append(lbl)
                d_cols.append(col)
        if d_vals:
            ax_r.pie(
                d_vals,
                labels=d_labels,
                colors=d_cols,
                startangle=90,
                counterclock=False,
                wedgeprops={"width": 0.42, "edgecolor": "white", "linewidth": 2},
                textprops={"fontsize": 9, "fontweight": "bold"},
            )
            ax_r.text(
                0,
                0,
                f"DUPLIKAT\n{tot_dup_all:,}\n({tot_dup_all*100/max(tot_seb,1):.1f}%)\nHemat {saved_mb:.1f} MB",
                ha="center",
                va="center",
                fontsize=9.8,
                fontweight="bold",
                color="#1E1B4B",
            )
        dedup_status_lbl = (
            f"Aktif (Hamming <= {cfg.get('dhash_hamming', 2)}, {cfg.get('dedup_scope', 'per_folder')})"
            if cfg.get("dedup_enabled", True)
            else "Nonaktif"
        )
        ax_r.set_title("Proporsi Citra Unik vs Duplikat", fontsize=11.5, fontweight="bold", pad=10)
        fig.suptitle(
            f"Analisis Deduplikasi Citra — Status: {dedup_status_lbl}",
            fontsize=12.8,
            fontweight="bold",
            y=0.98,
        )
        plt.tight_layout(rect=[0, 0, 1, 0.94])
        fig.savefig(p6, dpi=150)
        plt.close(fig)
        saved["grafik_06"] = p6

    return saved


def build_contact_sheet(
    recs: List[ImageAudit],
    title: str,
    title_color: str,
    save_path: Path,
    max_items: int = 15,
    cols: int = 5,
) -> Optional[Path]:
    """Buat dan simpan contact sheet PNG pratinjau 3-zona."""
    if not recs:
        return None

    picks = recs[:max_items]
    rows = math.ceil(len(picks) / cols)
    save_path.parent.mkdir(parents=True, exist_ok=True)

    with _PLOT_LOCK:
        fig, axes = plt.subplots(rows, cols, figsize=(cols * 3.0, rows * 3.2), dpi=130)
        axes_arr = np.atleast_2d(axes)
        if axes_arr.shape != (rows, cols):
            axes_arr = axes_arr.reshape(rows, cols)

        for idx in range(rows * cols):
            r_i, c_i = divmod(idx, cols)
            ax = axes_arr[r_i, c_i]
            ax.axis("off")
            if idx >= len(picks):
                continue
            rec = picks[idx]
            try:
                with Image.open(rec.filepath) as im:
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    im.thumbnail((280, 280))
                    ax.imshow(im)
            except Exception:
                ax.text(0.5, 0.5, "FILE RUSAK", ha="center", va="center", color="red", fontweight="bold")

            short_name = rec.filename if len(rec.filename) <= 22 else rec.filename[:19] + "..."
            tag = rec.status.replace("TOLAK_", "").replace("LOLOS_", "")
            ax.set_title(
                f"{short_name}\n[{tag}] Skor:{rec.quality_score:.0f}\n"
                f"pLap:{rec.patch_lap_top25:.0f} | Coh:{rec.coherence:.2f} | FFT:{rec.fft_hf_ratio:.3f}",
                fontsize=7.8,
                color=title_color,
                fontweight="bold",
            )

        fig.suptitle(title, fontsize=13, fontweight="bold", color=title_color, y=0.995)
        plt.tight_layout(rect=[0, 0, 1, 0.965])
        fig.savefig(save_path, dpi=135, bbox_inches="tight")
        plt.close(fig)

    return save_path


def pick_zone_samples(records: List[ImageAudit], max_items: int = 15) -> Dict[str, List[ImageAudit]]:
    """Ambil sampel representatif untuk 4 zona (Ditolak Blur, Soft Terambil, Tajam, & Duplikat)."""
    rejected = [
        r for r in records
        if r.status not in PASS_STATUSES and r.status not in ("TOLAK_RUSAK", "TOLAK_DUPLIKAT")
    ]
    rejected.sort(key=lambda r: r.quality_score, reverse=True)

    duplicates = [r for r in records if r.status == "TOLAK_DUPLIKAT"]
    duplicates.sort(key=lambda r: (r.dup_hamming if r.dup_hamming >= 0 else 99, -r.quality_score))

    soft = [r for r in records if r.status == "LOLOS_SOFT_JELAS"]
    soft.sort(key=lambda r: r.quality_score)

    sharp = [r for r in records if r.status == "LOLOS_TAJAM"]
    sharp.sort(key=lambda r: r.quality_score, reverse=True)
    if len(sharp) > max_items:
        idxs = np.linspace(0, len(sharp) - 1, max_items, dtype=int)
        sharp_sample = [sharp[int(i)] for i in idxs]
    else:
        sharp_sample = sharp

    return {
        "rejected": rejected[:max_items],
        "soft": soft[:max_items],
        "sharp": sharp_sample[:max_items],
        "duplicate": duplicates[:max_items],
    }
