"""Modul ekspor dataset hasil seleksi (ZIP / Folder), karantina ditolak, & laporan audit."""

from __future__ import annotations

import json
import shutil
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
from PIL import Image, ImageOps

from app.config import IMAGE_EXTS, MODE_SELEKSI, PASS_STATUSES, RunSettings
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


def _export_batch_to_dir(
    recs: List[ImageAudit],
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
        if is_reject:
            dst = target_dir / rec.status / rec.rel_path
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        else:
            dst = target_dir / rec.rel_path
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
    """Ekspor foto lolos, karantina foto ditolak, laporan CSV/JSON/TXT, grafik, dan contact sheet."""
    if dataset.output_path.resolve() == dataset.input_path.resolve():
        raise ValueError("Folder output tidak boleh sama dengan folder input.")
    if dataset.reject_path.resolve() == dataset.input_path.resolve():
        raise ValueError("Folder karantina tidak boleh sama dengan folder input.")

    want_zip = settings.export_format in ("zip", "both")
    want_folder = settings.export_format in ("folder", "both")

    dataset.base_out.mkdir(parents=True, exist_ok=True)
    dataset.report_path.mkdir(parents=True, exist_ok=True)

    passed_records = [r for r in records if r.status in PASS_STATUSES]
    rejected_all = [r for r in records if r.status not in PASS_STATUSES]

    local_stage = cache_root / "_work_export" / dataset.dataset_name
    stage_pass = local_stage / "hasil_seleksi"
    stage_rej = local_stage / "ditolak_blur"

    output_zip = dataset.base_out / f"{dataset.dataset_name}_hasil_seleksi.zip"
    reject_zip = dataset.base_out / f"{dataset.dataset_name}_ditolak_blur.zip"
    saved_outputs: Dict[str, Optional[str]] = {
        "output_dir": None,
        "output_zip": None,
        "reject_dir": None,
        "reject_zip": None,
        "report_dir": str(dataset.report_path),
    }

    try:
        if want_zip:
            _export_batch_to_dir(
                passed_records,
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
                desc="Mengemas ZIP hasil seleksi",
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
            saved_outputs["output_zip"] = str(output_zip)

            if settings.save_rejected and rejected_all:
                _export_batch_to_dir(
                    rejected_all,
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
                    desc="Mengemas ZIP karantina ditolak",
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
                saved_outputs["reject_zip"] = str(reject_zip)

        if want_folder:
            if settings.overwrite_output and dataset.output_path.exists():
                shutil.rmtree(dataset.output_path)
            if want_zip and stage_pass.exists():
                if on_progress:
                    on_progress("export_folder", 0, 1, "Menyalin folder hasil seleksi...")
                shutil.copytree(stage_pass, dataset.output_path, dirs_exist_ok=True)
                if on_progress:
                    on_progress("export_folder", 1, 1, "Folder hasil seleksi selesai disalin.")
            else:
                _export_batch_to_dir(
                    passed_records,
                    dataset.output_path,
                    is_reject=False,
                    settings=settings,
                    phase="export_folder",
                    desc="Menyalin foto lolos ke folder",
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
            saved_outputs["output_dir"] = str(dataset.output_path)

            if settings.save_rejected and rejected_all:
                if settings.overwrite_output and dataset.reject_path.exists():
                    shutil.rmtree(dataset.reject_path)
                if want_zip and stage_rej.exists():
                    shutil.copytree(stage_rej, dataset.reject_path, dirs_exist_ok=True)
                else:
                    _export_batch_to_dir(
                        rejected_all,
                        dataset.reject_path,
                        is_reject=True,
                        settings=settings,
                        phase="export_reject",
                        desc="Menyalin foto ditolak ke folder",
                        on_progress=on_progress,
                        cancel_event=cancel_event,
                    )
                saved_outputs["reject_dir"] = str(dataset.reject_path)

        # Simpan Laporan Audit & Grafik
        _check_cancel(cancel_event)
        if on_progress:
            on_progress("report", 0, 3, "Menulis laporan CSV, JSON, dan ringkasan TXT...")

        df_audit.to_csv(dataset.report_path / "detail_audit_semua_foto.csv", index=False, encoding="utf-8")
        df_summary.to_csv(dataset.report_path / "ringkasan_per_folder.csv", index=False, encoding="utf-8")

        tot_all = len(df_audit)
        tot_tajam = int((df_audit["status"] == "LOLOS_TAJAM").sum())
        tot_soft = int((df_audit["status"] == "LOLOS_SOFT_JELAS").sum())
        tot_pass = tot_tajam + tot_soft
        tot_rej = tot_all - tot_pass

        summary_json = {
            "mode_seleksi": MODE_SELEKSI,
            "preset_toleransi": settings.preset,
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
                "duplikat": int((df_audit["status"] == "TOLAK_DUPLIKAT").sum()),
                "rusak": int((df_audit["status"] == "TOLAK_RUSAK").sum()),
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
            f"Sumber Input      : {dataset.source_path}",
            f"Format Simpan     : {settings.export_format}",
            f"Output Utama      : {saved_outputs['output_zip'] or saved_outputs['output_dir']}",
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
                f"  - Duplikat (MD5/dHash)       : {summary_json['rincian_ditolak']['duplikat']:,} citra",
                f"  - File Korup / Rusak         : {summary_json['rincian_ditolak']['rusak']:,} citra",
                "======================================================================================",
            ]
        )
        (dataset.report_path / "laporan_total_sebelum_sesudah.txt").write_text(
            "\n".join(txt_lines) + "\n", encoding="utf-8"
        )

        if on_progress:
            on_progress("report", 1, 3, "Menghasilkan 5 grafik diagnostik PNG...")
        generate_all_charts(df_audit, df_summary, cfg, save_dir=dataset.report_path)

        if on_progress:
            on_progress("report", 2, 3, "Menghasilkan contact sheet 3-zona...")
        samples = pick_zone_samples(records, max_items=15)
        build_contact_sheet(
            samples["rejected"],
            title=f"ZONA 1 — DITOLAK (Borderline -> Terburuk) | Total Ditolak: {len(rejected_all):,}",
            title_color="#B91C1C",
            save_path=dataset.report_path / "sampel_01_ditolak_blur.png",
        )
        build_contact_sheet(
            samples["soft"],
            title=f"ZONA 2 — LOLOS AGAK SOFT TAPI JELAS (TERAMBIL) | Total: {tot_soft:,}",
            title_color="#B45309",
            save_path=dataset.report_path / "sampel_02_lolos_soft_terambil.png",
        )
        build_contact_sheet(
            samples["sharp"],
            title=f"ZONA 3 — LOLOS TAJAM (TERAMBIL) | Total: {tot_tajam:,}",
            title_color="#157A4B",
            save_path=dataset.report_path / "sampel_03_lolos_tajam.png",
        )

        if on_progress:
            on_progress("report", 3, 3, "Ekspor dataset & seluruh laporan selesai!")
    finally:
        if local_stage.exists():
            shutil.rmtree(local_stage, ignore_errors=True)

    return saved_outputs
