"""Modul ekspor dataset hasil seleksi (hasil_seleksi.zip, sebelum_hasil.zip, ditolak.zip) & laporan audit."""

from __future__ import annotations

import json
import shutil
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from PIL import Image, ImageOps

from app.config import IMAGE_EXTS, MODE_SELEKSI, RunSettings, get_pass_statuses
from app.core.archive import JobCancelledError, ProgressCallback, ResolvedDataset
from app.core.metrics import ImageAudit
from app.core.visualization import build_contact_sheet, generate_all_charts, pick_zone_samples


def _check_cancel(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelledError("Ekspor dihentikan oleh pengguna.")


def _export_one_file(src: Path, dst: Path, copy_original: bool, resize_max: int, jpeg_quality: int) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if copy_original:
        shutil.copy2(src, dst)
        return
    dst_jpg = dst.with_suffix(".jpg")
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode != "RGB":
            im = im.convert("RGB")
        if resize_max > 0 and max(im.size) > resize_max:
            im.thumbnail((resize_max, resize_max), Image.Resampling.LANCZOS)
        im.save(dst_jpg, format="JPEG", quality=jpeg_quality, optimize=True)


def _prepare_dir(target: Path, overwrite: bool) -> None:
    if target.exists() and overwrite:
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)


def build_export_relative_paths(
    passed_records: List[ImageAudit],
    rejected_records: List[ImageAudit],
    rename_by_zone: bool,
    copy_original: bool,
) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Tentukan path tujuan relatif untuk setiap file lolos & ditolak.

    Jika rename_by_zone=True, foto lolos diberi nama berurutan per folder/kelas
    dengan format `<jenis>_<urutan_jenis>_<urutan_total_folder>`:
      - LOLOS_TAJAM      -> tajam_001_001.jpg, tajam_002_002.jpg, ...
      - LOLOS_SOFT_JELAS -> soft_jelas_001_005.jpg, soft_jelas_002_006.jpg, ...
    """
    pass_rel_map: Dict[str, str] = {}
    rej_rel_map: Dict[str, str] = {}

    if rename_by_zone:
        by_folder: Dict[str, List[ImageAudit]] = {}
        for r in passed_records:
            by_folder.setdefault(r.folder_kelas, []).append(r)

        for folder, grp in by_folder.items():
            grp.sort(key=lambda x: (0 if x.status == "LOLOS_TAJAM" else 1, -x.quality_score, x.filename))
            pad_total = max(3, len(str(len(grp))))
            type_totals = {
                "LOLOS_TAJAM": sum(1 for x in grp if x.status == "LOLOS_TAJAM"),
                "LOLOS_SOFT_JELAS": sum(1 for x in grp if x.status == "LOLOS_SOFT_JELAS"),
            }
            type_counts: Dict[str, int] = {}
            for folder_idx, r in enumerate(grp, 1):
                prefix = "tajam" if r.status == "LOLOS_TAJAM" else "soft_jelas"
                type_idx = type_counts.get(r.status, 0) + 1
                type_counts[r.status] = type_idx
                pad_type = max(3, len(str(max(type_totals.get(r.status, 1), 1))))
                ext = (Path(r.filename).suffix.lower() or ".jpg") if copy_original else ".jpg"
                new_name = f"{prefix}_{type_idx:0{pad_type}d}_{folder_idx:0{pad_total}d}{ext}"
                rel_dst = new_name if folder == "(root)" else f"{folder}/{new_name}"
                pass_rel_map[r.rel_path] = rel_dst
    else:
        for r in passed_records:
            if copy_original:
                pass_rel_map[r.rel_path] = r.rel_path
            else:
                pass_rel_map[r.rel_path] = Path(r.rel_path).with_suffix(".jpg").as_posix()

    for r in rejected_records:
        bucket = "SOFT_JELAS_TIDAK_DIAMBIL" if r.status == "LOLOS_SOFT_JELAS" else r.status
        rej_rel_map[r.rel_path] = f"{bucket}/{r.rel_path}"

    return pass_rel_map, rej_rel_map


def _export_batch_to_dir(
    recs: List[ImageAudit],
    rel_map: Dict[str, str],
    target_dir: Path,
    is_reject: bool,
    settings: RunSettings,
    phase: str,
    desc: str,
    on_progress: Optional[ProgressCallback],
    cancel_event: Optional[threading.Event],
) -> int:
    _prepare_dir(target_dir, overwrite=True)
    total = max(len(recs), 1)
    done = 0

    def _job(rec: ImageAudit) -> None:
        _check_cancel(cancel_event)
        src = Path(rec.filepath)
        if not src.exists():
            return
        rel_dst = rel_map.get(rec.rel_path, rec.rel_path)
        dst = target_dir / rel_dst
        if is_reject:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        else:
            _export_one_file(src, dst, settings.copy_original, settings.resize_max, settings.jpeg_quality)

    with ThreadPoolExecutor(max_workers=settings.workers) as ex:
        futs = [ex.submit(_job, r) for r in recs]
        for fut in as_completed(futs):
            _check_cancel(cancel_event)
            fut.result()
            done += 1
            if on_progress and (done == len(recs) or done % 20 == 0):
                on_progress(phase, done, total, f"{desc}: {done:,}/{len(recs):,} file")

    return sum(1 for p in target_dir.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTS)


def _make_zip_with_progress(
    src_dir: Path,
    zip_path: Path,
    desc: str,
    on_progress: Optional[ProgressCallback],
    cancel_event: Optional[threading.Event],
) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in src_dir.rglob("*") if p.is_file())
    total = max(len(files), 1)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for idx, f in enumerate(files, 1):
            _check_cancel(cancel_event)
            zf.write(f, arcname=f.relative_to(src_dir).as_posix())
            if on_progress and (idx == len(files) or idx % 25 == 0):
                on_progress("export_zip", idx, total, f"{desc}: {idx:,}/{len(files):,} file")
    return zip_path


def _make_before_zip_direct(
    records: List[ImageAudit],
    zip_path: Path,
    on_progress: Optional[ProgressCallback],
    cancel_event: Optional[threading.Event],
) -> Path:
    """Kemas seluruh citra awal langsung menjadi sebelum_hasil.zip tanpa staging ganda."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    existing = [r for r in records if Path(r.filepath).exists()]
    total = max(len(existing), 1)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for idx, rec in enumerate(existing, 1):
            _check_cancel(cancel_event)
            zf.write(Path(rec.filepath), arcname=rec.rel_path)
            if on_progress and (idx == len(existing) or idx % 25 == 0):
                on_progress(
                    "export_before",
                    idx,
                    total,
                    f"Mengemas sebelum_hasil.zip: {idx:,}/{len(existing):,} file",
                )
    return zip_path


def export_dataset_and_reports(
    dataset: ResolvedDataset,
    records: List[ImageAudit],
    df_audit: pd.DataFrame,
    df_summary: pd.DataFrame,
    settings: RunSettings,
    cfg: Dict[str, Any],
    cache_root: Path,
    on_progress: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """Ekspor hasil_seleksi.zip, sebelum_hasil.zip, ditolak.zip (+ folder opsional) & laporan."""
    if dataset.output_path.resolve() == dataset.input_path.resolve():
        raise ValueError("Folder output tidak boleh sama dengan folder input.")
    if dataset.reject_path.resolve() == dataset.input_path.resolve():
        raise ValueError("Folder karantina tidak boleh sama dengan folder input.")

    want_zip = settings.export_format in ("zip", "both")
    want_folder = settings.export_format in ("folder", "both")
    pass_statuses = get_pass_statuses(settings.include_soft_jelas)

    dataset.base_out.mkdir(parents=True, exist_ok=True)
    dataset.report_path.mkdir(parents=True, exist_ok=True)

    passed_records = [r for r in records if r.status in pass_statuses]
    rejected_all = [r for r in records if r.status not in pass_statuses]

    pass_rel_map, rej_rel_map = build_export_relative_paths(
        passed_records=passed_records,
        rejected_records=rejected_all,
        rename_by_zone=settings.rename_by_zone,
        copy_original=settings.copy_original,
    )

    local_stage = cache_root / "_work_export" / dataset.dataset_name
    stage_pass = local_stage / "hasil_seleksi"
    stage_rej = local_stage / "ditolak"

    output_zip = dataset.base_out / "hasil_seleksi.zip"
    before_zip = dataset.base_out / "sebelum_hasil.zip"
    reject_zip = dataset.base_out / "ditolak.zip"

    saved_outputs: Dict[str, Optional[str]] = {
        "output_dir": None,
        "output_zip": None,
        "before_dir": None,
        "before_zip": None,
        "reject_dir": None,
        "reject_zip": None,
        "report_dir": str(dataset.report_path),
    }

    try:
        if want_zip:
            _export_batch_to_dir(
                passed_records,
                pass_rel_map,
                stage_pass,
                is_reject=False,
                settings=settings,
                phase="export_pass",
                desc="Menyiapkan foto lolos",
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
            _make_zip_with_progress(
                stage_pass,
                output_zip,
                desc="Mengemas hasil_seleksi.zip",
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
            saved_outputs["output_zip"] = str(output_zip)

            if settings.save_before_archive and records:
                _make_before_zip_direct(
                    records=records,
                    zip_path=before_zip,
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
                saved_outputs["before_zip"] = str(before_zip)

            if settings.save_rejected and rejected_all:
                _export_batch_to_dir(
                    rejected_all,
                    rej_rel_map,
                    stage_rej,
                    is_reject=True,
                    settings=settings,
                    phase="export_reject",
                    desc="Menyiapkan foto ditolak",
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
                _make_zip_with_progress(
                    stage_rej,
                    reject_zip,
                    desc="Mengemas ditolak.zip",
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
                saved_outputs["reject_zip"] = str(reject_zip)

        if want_folder:
            if settings.overwrite_output and dataset.output_path.exists():
                shutil.rmtree(dataset.output_path)
            if want_zip and stage_pass.exists():
                if on_progress:
                    on_progress("export_folder", 0, 1, "Menyalin folder hasil_seleksi...")
                shutil.copytree(stage_pass, dataset.output_path, dirs_exist_ok=True)
                if on_progress:
                    on_progress("export_folder", 1, 1, "Folder hasil_seleksi selesai disalin.")
            else:
                _export_batch_to_dir(
                    passed_records,
                    pass_rel_map,
                    dataset.output_path,
                    is_reject=False,
                    settings=settings,
                    phase="export_folder",
                    desc="Menyalin foto lolos ke folder hasil_seleksi",
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
            saved_outputs["output_dir"] = str(dataset.output_path)

            if settings.save_before_archive and records:
                before_rel_map = {r.rel_path: r.rel_path for r in records}
                _export_batch_to_dir(
                    records,
                    before_rel_map,
                    dataset.before_path,
                    is_reject=True,
                    settings=settings,
                    phase="export_before",
                    desc="Menyalin citra awal ke folder sebelum_hasil",
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
                saved_outputs["before_dir"] = str(dataset.before_path)

            if settings.save_rejected and rejected_all:
                if settings.overwrite_output and dataset.reject_path.exists():
                    shutil.rmtree(dataset.reject_path)
                if want_zip and stage_rej.exists():
                    shutil.copytree(stage_rej, dataset.reject_path, dirs_exist_ok=True)
                else:
                    _export_batch_to_dir(
                        rejected_all,
                        rej_rel_map,
                        dataset.reject_path,
                        is_reject=True,
                        settings=settings,
                        phase="export_reject",
                        desc="Menyalin foto ditolak ke folder ditolak",
                        on_progress=on_progress,
                        cancel_event=cancel_event,
                    )
                saved_outputs["reject_dir"] = str(dataset.reject_path)

        # Simpan Laporan Audit & Grafik (tambahkan kolom exported_rel_path)
        _check_cancel(cancel_event)
        if on_progress:
            on_progress("report", 0, 3, "Menulis laporan CSV, JSON, dan ringkasan TXT...")

        df_audit_out = df_audit.copy()
        df_audit_out["exported_rel_path"] = df_audit_out["rel_path"].map(
            lambda rp: pass_rel_map.get(rp) or rej_rel_map.get(rp) or ""
        )
        df_audit_out.to_csv(dataset.report_path / "detail_audit_semua_foto.csv", index=False, encoding="utf-8")
        df_summary.to_csv(dataset.report_path / "ringkasan_per_folder.csv", index=False, encoding="utf-8")

        # Daftar pasangan duplikat yang dibuang beserta file tajam yang dipertahankan
        score_by_rel = {r.rel_path: r.quality_score for r in records}
        dup_rows = [
            {
                "folder_kelas": r.folder_kelas,
                "file_duplikat_dibuang": r.rel_path,
                "file_asli_dipertahankan": r.dup_of,
                "jenis_duplikat": r.dup_type or "DUPLIKAT",
                "jarak_hamming": r.dup_hamming,
                "skor_duplikat": r.quality_score,
                "skor_asli_dipertahankan": score_by_rel.get(r.dup_of, 0.0),
                "ukuran_dihemat_kb": r.file_size_kb,
            }
            for r in records
            if r.status == "TOLAK_DUPLIKAT"
        ]
        pd.DataFrame(dup_rows).to_csv(
            dataset.report_path / "daftar_duplikat_dibuang.csv", index=False, encoding="utf-8"
        )

        tot_all = len(df_audit)
        tot_tajam = int((df_audit["status"] == "LOLOS_TAJAM").sum())
        tot_soft = int((df_audit["status"] == "LOLOS_SOFT_JELAS").sum())
        tot_pass = tot_tajam + tot_soft if settings.include_soft_jelas else tot_tajam
        tot_rej = tot_all - tot_pass
        tot_dup = int((df_audit["status"] == "TOLAK_DUPLIKAT").sum())
        tot_dup_md5 = int(((df_audit["status"] == "TOLAK_DUPLIKAT") & (df_audit["dup_type"] == "EKSAK_MD5")).sum())
        tot_dup_dhash = int(((df_audit["status"] == "TOLAK_DUPLIKAT") & (df_audit["dup_type"] == "MIRIP_DHASH")).sum())
        dup_saved_mb = round(
            float(df_audit.loc[df_audit["status"] == "TOLAK_DUPLIKAT", "file_size_kb"].sum()) / 1024.0, 2
        )

        summary_json = {
            "mode_seleksi": MODE_SELEKSI,
            "preset_toleransi": settings.preset,
            "ambil_soft_jelas": settings.include_soft_jelas,
            "penamaan_otomatis_zona": settings.rename_by_zone,
            "input_source": str(dataset.source_path),
            "input_type": "zip" if dataset.is_archive_input else "folder",
            "format_simpan": settings.export_format,
            **saved_outputs,
            "parameter_filter": cfg,
            "total_sebelum_seleksi": tot_all,
            "total_terambil": tot_pass,
            "total_lolos_tajam": tot_tajam,
            "total_lolos_soft_jelas": tot_soft,
            "persen_terambil": round(tot_pass * 100.0 / max(tot_all, 1), 2),
            "total_ditolak": tot_rej,
            "rincian_ditolak": {
                "blur_parah": int((df_audit["status"] == "TOLAK_BLUR_PARAH").sum()),
                "motion_blur": int((df_audit["status"] == "TOLAK_MOTION_BLUR").sum()),
                "pencahayaan": int((df_audit["status"] == "TOLAK_PENCAHAYAAN").sum()),
                "resolusi": int((df_audit["status"] == "TOLAK_RESOLUSI").sum()),
                "duplikat": tot_dup,
                "rusak": int((df_audit["status"] == "TOLAK_RUSAK").sum()),
                "soft_tidak_diambil": 0 if settings.include_soft_jelas else tot_soft,
            },
            "analisis_duplikat": {
                "aktif": bool(cfg.get("dedup_enabled", True)),
                "cakupan": cfg.get("dedup_scope", "per_folder"),
                "batas_hamming_dhash": int(cfg.get("dhash_hamming", 2)),
                "total_duplikat_dibuang": tot_dup,
                "duplikat_eksak_md5": tot_dup_md5,
                "duplikat_mirip_dhash": tot_dup_dhash,
                "persen_duplikat": round(tot_dup * 100.0 / max(tot_all, 1), 2),
                "hemat_ruang_mb": dup_saved_mb,
            },
            "ringkasan_per_folder": df_summary.to_dict(orient="records"),
        }
        (dataset.report_path / "ringkasan_seleksi.json").write_text(
            json.dumps(summary_json, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        txt_lines = [
            "======================================================================================",
            "  LAPORAN SELEKSI CITRA BLUR MULTI-METRIK (MODE: AMBIL SEMUA)",
            "======================================================================================",
            f"Preset Toleransi  : {settings.preset}",
            f"Ambil Soft Jelas  : {'Ya (Tajam + Soft Jelas)' if settings.include_soft_jelas else 'Tidak (Hanya Tajam)'}",
            f"Penamaan File     : {'Otomatis (tajam_001_001, soft_jelas_001_002)' if settings.rename_by_zone else 'Nama Asli'}",
            f"Sumber Input      : {dataset.source_path}",
            f"Output Seleksi    : {saved_outputs['output_zip'] or saved_outputs['output_dir']}",
            f"Arsip Sebelum     : {saved_outputs['before_zip'] or saved_outputs['before_dir'] or '-'}",
            f"Arsip Ditolak     : {saved_outputs['reject_zip'] or saved_outputs['reject_dir'] or '-'}",
            f"Deduplikasi       : {'Aktif' if cfg['dedup_enabled'] else 'Nonaktif (Ambil Semua)'}",
            "",
            "--------------------------------------------------------------------------------------",
            "1. RINGKASAN PER FOLDER / KELAS",
            "--------------------------------------------------------------------------------------",
            f"{'Folder/Kelas':<30} | {'Awal':>6} | {'Tajam':>6} | {'Soft':>6} | {'Terambil':>8} | {'Ditolak':>7} | {'%Lolos':>6}",
            "-" * 86,
        ]
        for _, r in df_summary.iterrows():
            nm = str(r["Folder_Kelas"])
            nm = nm if len(nm) <= 30 else nm[:27] + "..."
            txt_lines.append(
                f"{nm:<30} | {int(r['Sebelum']):>6,d} | {int(r['Lolos_Tajam']):>6,d} | "
                f"{int(r['Lolos_Soft_Jelas']):>6,d} | {int(r['Total_Terambil']):>8,d} | "
                f"{int(r['Total_Ditolak']):>7,d} | {r['Persen_Terambil']:>5.1f}%"
            )
        txt_lines.extend(
            [
                "-" * 86,
                f"{'TOTAL':<30} | {tot_all:>6,d} | {tot_tajam:>6,d} | {tot_soft:>6,d} | {tot_pass:>8,d} | {tot_rej:>7,d} | {tot_pass*100/max(tot_all,1):>5.1f}%",
                "",
                "--------------------------------------------------------------------------------------",
                "2. RINCIAN PENOLAKAN",
                "--------------------------------------------------------------------------------------",
                f"  - Blur Parah / Out-of-Focus  : {summary_json['rincian_ditolak']['blur_parah']:,} citra",
                f"  - Motion Blur / Tersapu      : {summary_json['rincian_ditolak']['motion_blur']:,} citra",
                f"  - Gelap / Silau / Polos      : {summary_json['rincian_ditolak']['pencahayaan']:,} citra",
                f"  - Resolusi Terlalu Kecil     : {summary_json['rincian_ditolak']['resolusi']:,} citra",
                f"  - Duplikat (MD5/dHash)       : {tot_dup:,} citra (Eksak MD5: {tot_dup_md5:,} | Mirip dHash: {tot_dup_dhash:,} | Hemat: {dup_saved_mb:.2f} MB)",
                f"  - File Korup / Rusak         : {summary_json['rincian_ditolak']['rusak']:,} citra",
                f"  - Soft Jelas Tidak Diambil   : {summary_json['rincian_ditolak']['soft_tidak_diambil']:,} citra",
                "======================================================================================",
            ]
        )
        (dataset.report_path / "laporan_total_sebelum_sesudah.txt").write_text(
            "\n".join(txt_lines) + "\n", encoding="utf-8"
        )

        if on_progress:
            on_progress("report", 1, 3, "Menghasilkan 6 grafik diagnostik & analisis duplikat PNG...")
        generate_all_charts(
            df_audit,
            df_summary,
            cfg,
            save_dir=dataset.report_path,
            include_soft_jelas=settings.include_soft_jelas,
        )

        if on_progress:
            on_progress("report", 2, 3, "Menghasilkan contact sheet 4-zona (termasuk duplikat)...")
        samples = pick_zone_samples(records, max_items=15)
        build_contact_sheet(
            samples["rejected"],
            title=f"ZONA 1 — DITOLAK BLUR/KUALITAS | Total: {len(samples['rejected']):,}",
            title_color="#B91C1C",
            save_path=dataset.report_path / "sampel_01_ditolak_blur.png",
        )
        build_contact_sheet(
            samples["soft"],
            title=f"ZONA 2 — SOFT JELAS ({'TERAMBIL' if settings.include_soft_jelas else 'TIDAK DIAMBIL'}) | Total: {tot_soft:,}",
            title_color="#B45309",
            save_path=dataset.report_path / "sampel_02_lolos_soft_terambil.png",
        )
        build_contact_sheet(
            samples["sharp"],
            title=f"ZONA 3 — LOLOS TAJAM (TERAMBIL) | Total: {tot_tajam:,}",
            title_color="#157A4B",
            save_path=dataset.report_path / "sampel_03_lolos_tajam.png",
        )
        if samples.get("duplicate"):
            build_contact_sheet(
                samples["duplicate"],
                title=f"ZONA 4 — DUPLIKAT DIBUANG (MD5 & dHash) | Total: {tot_dup:,}",
                title_color="#4F46E5",
                save_path=dataset.report_path / "sampel_04_duplikat_dibuang.png",
            )

        if on_progress:
            on_progress("report", 3, 3, "Ekspor hasil_seleksi.zip, sebelum_hasil.zip, ditolak.zip & laporan selesai!")
    finally:
        if local_stage.exists():
            shutil.rmtree(local_stage, ignore_errors=True)

    return saved_outputs
