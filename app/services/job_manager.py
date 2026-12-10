"""Manajer eksekusi latar belakang dengan pelacakan progres real-time & pembatalan aman."""

from __future__ import annotations

import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from app.config import RunSettings, get_pass_statuses
from app.core.archive import JobCancelledError, ResolvedDataset, resolve_input_source
from app.core.exporter import export_dataset_and_reports
from app.core.metrics import (
    ImageAudit,
    apply_optional_deduplication,
    build_audit_and_summary,
    evaluate_single_image,
)
from app.core.visualization import (
    build_before_after_table,
    generate_all_charts,
    pick_zone_samples,
)
from app.services.history_store import HistoryStore


class JobManager:
    """Menjalankan pipeline analisis & ekspor secara asinkron dengan state thread-safe."""

    def __init__(self, cache_root: Path) -> None:
        self.cache_root = cache_root
        self.cache_root.mkdir(parents=True, exist_ok=True)
        self.history = HistoryStore(self.cache_root / "history")
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._active_run_id: Optional[str] = None

        self._state: Dict[str, Any] = {
            "status": "idle",  # idle | running | done | cancelled | error
            "job_type": None,  # analyze | export | None
            "run_id": None,
            "phase": "idle",
            "phase_label": "Siap memproses dataset",
            "current": 0,
            "total": 0,
            "percent": 0.0,
            "message": "Pilih file ZIP atau folder dataset lalu klik Mulai Analisis.",
            "speed": 0.0,
            "elapsed_sec": 0.0,
            "eta_sec": None,
            "error": None,
            "has_results": False,
            "has_export": False,
            "updated_at": time.time(),
        }

        self._dataset: Optional[ResolvedDataset] = None
        self._records: List[ImageAudit] = []
        self._df_audit: Optional[pd.DataFrame] = None
        self._df_summary: Optional[pd.DataFrame] = None
        self._settings: Optional[RunSettings] = None
        self._cfg: Optional[Dict[str, Any]] = None
        self._chart_paths: Dict[str, Path] = {}
        self._zone_samples: Dict[str, List[Dict[str, Any]]] = {}
        self._export_outputs: Optional[Dict[str, Optional[str]]] = None
        self._phase_started_at: float = time.time()
        self._job_started_at: float = time.time()

    def is_running(self) -> bool:
        with self._lock:
            return self._state["status"] == "running"

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            snap = dict(self._state)
            if snap["status"] == "running":
                snap["elapsed_sec"] = round(time.time() - self._job_started_at, 1)
            return snap

    def cancel(self) -> bool:
        with self._lock:
            if self._state["status"] != "running":
                return False
            self._cancel_event.set()
            self._state["message"] = "Menghentikan proses dengan aman..."
            self._state["updated_at"] = time.time()
            return True

    def _update_progress(
        self,
        phase: str,
        current: int,
        total: int,
        message: str,
        overall_percent: Optional[float] = None,
    ) -> None:
        now = time.time()
        phase_labels = {
            "extract": "Ekstraksi Arsip",
            "discover": "Pemindaian Folder",
            "analyze": "Analisis Ketajaman 6-Metrik",
            "dedup": "Deduplikasi MD5 & dHash",
            "charts": "Pembuatan Grafik Diagnostik",
            "export_pass": "Menyiapkan Foto Lolos",
            "export_before": "Mengemas sebelum_hasil.zip",
            "export_zip": "Mengemas File ZIP",
            "export_folder": "Menyalin Folder Hasil",
            "export_reject": "Menyiapkan ditolak.zip",
            "report": "Menyimpan Laporan & Grafik",
            "done": "Selesai",
        }
        with self._lock:
            if self._state["phase"] != phase:
                self._phase_started_at = now
            phase_elapsed = max(now - self._phase_started_at, 0.05)
            speed = round(current / phase_elapsed, 1) if current > 0 else 0.0
            eta = round((total - current) / speed, 1) if (speed > 0 and total > current) else None
            pct = (
                overall_percent
                if overall_percent is not None
                else (round((current / max(total, 1)) * 100.0, 1) if total > 0 else 0.0)
            )
            self._state.update(
                {
                    "phase": phase,
                    "phase_label": phase_labels.get(phase, phase),
                    "current": current,
                    "total": total,
                    "percent": min(100.0, max(0.0, round(pct, 1))),
                    "message": message,
                    "speed": speed,
                    "elapsed_sec": round(now - self._job_started_at, 1),
                    "eta_sec": eta,
                    "updated_at": now,
                }
            )

    def start_analysis(self, settings: RunSettings) -> str:
        with self._lock:
            if self._state["status"] == "running":
                raise RuntimeError("Masih ada proses yang sedang berjalan. Hentikan dulu atau tunggu selesai.")
            run_id = uuid.uuid4().hex[:10]
            self._cancel_event.clear()
            self._job_started_at = time.time()
            self._phase_started_at = self._job_started_at
            self._export_outputs = None
            self._state.update(
                {
                    "status": "running",
                    "job_type": "analyze",
                    "run_id": run_id,
                    "phase": "discover",
                    "phase_label": "Mempersiapkan Sumber Data",
                    "current": 0,
                    "total": 0,
                    "percent": 1.0,
                    "message": "Memvalidasi lokasi input...",
                    "speed": 0.0,
                    "elapsed_sec": 0.0,
                    "eta_sec": None,
                    "error": None,
                    "has_export": False,
                    "updated_at": time.time(),
                }
            )

        self._worker_thread = threading.Thread(
            target=self._run_analysis_worker,
            args=(run_id, settings),
            daemon=True,
        )
        self._worker_thread.start()
        return run_id

    def _run_analysis_worker(self, run_id: str, settings: RunSettings) -> None:
        try:
            cfg = settings.build_filter_cfg()

            def _resolve_cb(phase: str, cur: int, tot: int, msg: str) -> None:
                if phase == "extract":
                    ov = 2.0 + (cur / max(tot, 1)) * 18.0
                else:
                    ov = 20.0 + (cur / max(tot, 1)) * 5.0
                self._update_progress(phase, cur, tot, msg, overall_percent=ov)

            dataset = resolve_input_source(
                input_source=settings.input_source,
                output_base_dir=settings.output_base_dir,
                cache_root=self.cache_root,
                reextract_zip=settings.reextract_zip,
                on_progress=_resolve_cb,
                cancel_event=self._cancel_event,
            )

            total_imgs = len(dataset.images)
            self._update_progress(
                "analyze",
                0,
                total_imgs,
                f"Menganalisis {total_imgs:,} citra dengan {settings.workers} worker...",
                overall_percent=25.0,
            )

            records: List[ImageAudit] = []
            done = 0
            with ThreadPoolExecutor(max_workers=settings.workers) as ex:
                futures = [
                    ex.submit(evaluate_single_image, item, dataset.input_path, cfg)
                    for item in dataset.images
                ]
                for fut in as_completed(futures):
                    if self._cancel_event.is_set():
                        for pending in futures:
                            pending.cancel()
                        raise JobCancelledError("Analisis dihentikan oleh pengguna.")
                    records.append(fut.result())
                    done += 1
                    if done == total_imgs or done % 10 == 0 or total_imgs < 100:
                        ov = 25.0 + (done / max(total_imgs, 1)) * 63.0
                        self._update_progress(
                            "analyze",
                            done,
                            total_imgs,
                            f"Menganalisis citra: {done:,}/{total_imgs:,}",
                            overall_percent=ov,
                        )

            records.sort(key=lambda r: r.rel_path)

            if cfg["dedup_enabled"]:
                self._update_progress(
                    "dedup",
                    0,
                    1,
                    f"Menjalankan deduplikasi MD5 & dHash (Hamming <= {cfg['dhash_hamming']})...",
                    overall_percent=90.0,
                )
                apply_optional_deduplication(
                    records,
                    int(cfg["dhash_hamming"]),
                    include_soft_jelas=settings.include_soft_jelas,
                    scope=settings.dedup_scope,
                )
                self._update_progress("dedup", 1, 1, "Deduplikasi selesai.", overall_percent=92.0)

            df_audit, df_summary = build_audit_and_summary(
                records,
                include_soft_jelas=settings.include_soft_jelas,
            )

            self._update_progress(
                "charts",
                0,
                1,
                "Menghasilkan 5 grafik diagnostik & sampel 3-zona...",
                overall_percent=94.0,
            )
            chart_dir = self.history.run_charts_dir(run_id)
            chart_paths = generate_all_charts(
                df_audit,
                df_summary,
                cfg,
                save_dir=chart_dir,
                include_soft_jelas=settings.include_soft_jelas,
            )

            index_by_rel = {r.rel_path: i for i, r in enumerate(records)}
            raw_zones = pick_zone_samples(records, max_items=18)
            zone_payload: Dict[str, List[Dict[str, Any]]] = {}
            for zone_key, items in raw_zones.items():
                zone_payload[zone_key] = [
                    {
                        "index": index_by_rel[r.rel_path],
                        "filename": r.filename,
                        "folder_kelas": r.folder_kelas,
                        "status": r.status,
                        "alasan": r.alasan,
                        "dup_type": r.dup_type,
                        "dup_of": r.dup_of,
                        "dup_hamming": r.dup_hamming,
                        "quality_score": r.quality_score,
                        "patch_lap_top25": round(r.patch_lap_top25, 1),
                        "coherence": round(r.coherence, 3),
                        "fft_hf_ratio": round(r.fft_hf_ratio, 4),
                        "width": r.width,
                        "height": r.height,
                    }
                    for r in items
                ]

            elapsed = round(time.time() - self._job_started_at, 1)
            pass_statuses = get_pass_statuses(settings.include_soft_jelas)
            tot_pass = sum(1 for r in records if r.status in pass_statuses)
            with self._lock:
                self._active_run_id = run_id
                self._dataset = dataset
                self._records = records
                self._df_audit = df_audit
                self._df_summary = df_summary
                self._settings = settings
                self._cfg = cfg
                self._chart_paths = chart_paths
                self._zone_samples = zone_payload

            results_snapshot = self.get_results()
            if results_snapshot is not None:
                self.history.save_run(
                    run_id=run_id,
                    dataset=dataset,
                    records=records,
                    results=results_snapshot,
                    settings=settings,
                    cfg=cfg,
                    chart_paths=chart_paths,
                    elapsed_sec=elapsed,
                )

            with self._lock:
                self._state.update(
                    {
                        "status": "done",
                        "phase": "done",
                        "phase_label": "Analisis Selesai",
                        "current": total_imgs,
                        "total": total_imgs,
                        "percent": 100.0,
                        "message": f"Analisis selesai dalam {elapsed} detik — {tot_pass:,}/{total_imgs:,} citra layak terambil (tersimpan ke Riwayat).",
                        "elapsed_sec": elapsed,
                        "eta_sec": 0.0,
                        "has_results": True,
                        "updated_at": time.time(),
                    }
                )
        except JobCancelledError as exc:
            with self._lock:
                self._state.update(
                    {
                        "status": "cancelled",
                        "phase": "cancelled",
                        "phase_label": "Dibatalkan",
                        "message": str(exc),
                        "eta_sec": None,
                        "updated_at": time.time(),
                    }
                )
        except Exception as exc:
            with self._lock:
                self._state.update(
                    {
                        "status": "error",
                        "phase": "error",
                        "phase_label": "Gagal",
                        "message": f"Terjadi kesalahan: {exc}",
                        "error": str(exc),
                        "eta_sec": None,
                        "updated_at": time.time(),
                    }
                )

    def start_export(self, export_overrides: Optional[Dict[str, Any]] = None) -> str:
        with self._lock:
            if self._state["status"] == "running":
                raise RuntimeError("Masih ada proses yang sedang berjalan.")
            if not self._dataset or not self._records or self._df_audit is None or self._df_summary is None or self._settings is None or self._cfg is None:
                raise RuntimeError("Belum ada hasil analisis. Jalankan Analisis terlebih dahulu.")

            settings = RunSettings(**asdict(self._settings))
            if export_overrides:
                for key in (
                    "output_base_dir",
                    "export_format",
                    "include_soft_jelas",
                    "rename_by_zone",
                    "save_before_archive",
                    "copy_original",
                    "resize_max",
                    "jpeg_quality",
                    "save_rejected",
                    "overwrite_output",
                    "workers",
                ):
                    if key in export_overrides and export_overrides[key] is not None:
                        setattr(settings, key, export_overrides[key])

            self._settings = settings
            self._cfg["include_soft_jelas"] = bool(settings.include_soft_jelas)
            self._df_audit, self._df_summary = build_audit_and_summary(
                self._records,
                include_soft_jelas=settings.include_soft_jelas,
            )

            base_out = (
                Path(settings.output_base_dir.strip().strip('"').strip("'")).expanduser().resolve()
                if settings.output_base_dir.strip()
                else self._dataset.base_out
            )
            dataset = ResolvedDataset(
                source_path=self._dataset.source_path,
                input_path=self._dataset.input_path,
                base_out=base_out,
                output_path=base_out / "hasil_seleksi",
                before_path=base_out / "sebelum_hasil",
                reject_path=base_out / "ditolak",
                report_path=base_out / "laporan_seleksi",
                dataset_name=self._dataset.dataset_name,
                is_archive_input=self._dataset.is_archive_input,
                images=self._dataset.images,
                group_counts=self._dataset.group_counts,
            )

            run_id = uuid.uuid4().hex[:10]
            self._cancel_event.clear()
            self._job_started_at = time.time()
            self._phase_started_at = self._job_started_at
            self._state.update(
                {
                    "status": "running",
                    "job_type": "export",
                    "run_id": run_id,
                    "phase": "export_pass",
                    "phase_label": "Memulai Ekspor",
                    "current": 0,
                    "total": len(self._records),
                    "percent": 2.0,
                    "message": "Menyiapkan ekspor hasil seleksi & laporan...",
                    "speed": 0.0,
                    "elapsed_sec": 0.0,
                    "eta_sec": None,
                    "error": None,
                    "updated_at": time.time(),
                }
            )

        self._worker_thread = threading.Thread(
            target=self._run_export_worker,
            args=(dataset, settings),
            daemon=True,
        )
        self._worker_thread.start()
        return run_id

    def _run_export_worker(self, dataset: ResolvedDataset, settings: RunSettings) -> None:
        try:
            phase_weights = {
                "export_pass": (5.0, 32.0),
                "export_zip": (32.0, 56.0),
                "export_before": (56.0, 72.0),
                "export_folder": (72.0, 82.0),
                "export_reject": (72.0, 85.0),
                "report": (85.0, 99.0),
            }

            def _exp_cb(phase: str, cur: int, tot: int, msg: str) -> None:
                lo, hi = phase_weights.get(phase, (5.0, 95.0))
                ov = lo + (cur / max(tot, 1)) * (hi - lo)
                self._update_progress(phase, cur, tot, msg, overall_percent=ov)

            outputs = export_dataset_and_reports(
                dataset=dataset,
                records=self._records,
                df_audit=self._df_audit,  # type: ignore[arg-type]
                df_summary=self._df_summary,  # type: ignore[arg-type]
                settings=settings,
                cfg=self._cfg,  # type: ignore[arg-type]
                cache_root=self.cache_root,
                on_progress=_exp_cb,
                cancel_event=self._cancel_event,
            )

            elapsed = round(time.time() - self._job_started_at, 1)
            active_id = self._active_run_id
            if active_id:
                self.history.update_export(active_id, outputs)
            with self._lock:
                self._dataset = dataset
                self._export_outputs = outputs
                self._state.update(
                    {
                        "status": "done",
                        "phase": "done",
                        "phase_label": "Ekspor Selesai",
                        "percent": 100.0,
                        "message": f"Ekspor & laporan selesai disimpan dalam {elapsed} detik!",
                        "elapsed_sec": elapsed,
                        "eta_sec": 0.0,
                        "has_export": True,
                        "updated_at": time.time(),
                    }
                )
        except JobCancelledError as exc:
            with self._lock:
                self._state.update(
                    {
                        "status": "cancelled",
                        "phase": "cancelled",
                        "phase_label": "Ekspor Dibatalkan",
                        "message": str(exc),
                        "eta_sec": None,
                        "updated_at": time.time(),
                    }
                )
        except Exception as exc:
            with self._lock:
                self._state.update(
                    {
                        "status": "error",
                        "phase": "error",
                        "phase_label": "Ekspor Gagal",
                        "message": f"Gagal mengekspor: {exc}",
                        "error": str(exc),
                        "eta_sec": None,
                        "updated_at": time.time(),
                    }
                )

    def get_results(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            if not self._dataset or self._df_audit is None or self._df_summary is None or self._settings is None:
                return None

            df_a = self._df_audit
            df_s = self._df_summary
            include_soft = bool(self._settings.include_soft_jelas)
            pass_statuses = get_pass_statuses(include_soft)
            tot_all = len(df_a)
            tot_tajam = int((df_a["status"] == "LOLOS_TAJAM").sum())
            tot_soft = int((df_a["status"] == "LOLOS_SOFT_JELAS").sum())
            tot_pass = tot_tajam + tot_soft if include_soft else tot_tajam
            tot_rej = tot_all - tot_pass
            valid = df_a[df_a["status"] != "TOLAK_RUSAK"]
            valid_pass = df_a[df_a["status"].isin(pass_statuses)]

            before_after = build_before_after_table(df_s).to_dict(orient="records")
            run_id = self._state.get("run_id") or "latest"

            charts_meta = [
                ("grafik_01", "Ringkasan Total Sebelum vs Sesudah & Persentase"),
                ("grafik_02", "Perbandingan Sebelum, Terambil & Ditolak per Folder/Kelas"),
                ("grafik_03", "Rincian Komposisi Status 3-Zona"),
                ("grafik_04", "Peta Sebaran Multi-Metrik Ketajaman Citra"),
                ("grafik_05", "Distribusi Skor Kualitas (0–100) Sebelum vs Sesudah"),
                ("grafik_06", "Analisis Deduplikasi (MD5 Eksak vs Near-Duplicate dHash)"),
            ]
            charts = [
                {
                    "key": k,
                    "title": title,
                    "path": str(self._chart_paths[k]),
                }
                for k, title in charts_meta
                if k in self._chart_paths
            ]

            tot_dup = int((df_a["status"] == "TOLAK_DUPLIKAT").sum())
            has_dup_type = "dup_type" in df_a.columns
            tot_dup_md5 = int(((df_a["status"] == "TOLAK_DUPLIKAT") & (df_a["dup_type"] == "EKSAK_MD5")).sum()) if has_dup_type else 0
            tot_dup_dhash = int(((df_a["status"] == "TOLAK_DUPLIKAT") & (df_a["dup_type"] == "MIRIP_DHASH")).sum()) if has_dup_type else 0
            dup_saved_mb = round(
                float(df_a.loc[df_a["status"] == "TOLAK_DUPLIKAT", "file_size_kb"].sum()) / 1024.0, 2
            )

            return {
                "run_id": run_id,
                "dataset_name": self._dataset.dataset_name,
                "source_path": str(self._dataset.source_path),
                "input_type": "zip" if self._dataset.is_archive_input else "folder",
                "base_out": str(self._dataset.base_out),
                "preset": self._settings.preset,
                "include_soft_jelas": include_soft,
                "rename_by_zone": bool(self._settings.rename_by_zone),
                "save_before_archive": bool(self._settings.save_before_archive),
                "dedup_enabled": self._settings.dedup_enabled,
                "dedup_scope": self._settings.dedup_scope,
                "dedup_summary": {
                    "total_duplikat": tot_dup,
                    "duplikat_md5": tot_dup_md5,
                    "duplikat_dhash": tot_dup_dhash,
                    "persen_duplikat": round(tot_dup * 100.0 / max(tot_all, 1), 1),
                    "hemat_mb": dup_saved_mb,
                },
                "kpi": {
                    "total_sebelum": tot_all,
                    "total_terambil": tot_pass,
                    "lolos_tajam": tot_tajam,
                    "lolos_soft": tot_soft,
                    "total_ditolak": tot_rej,
                    "persen_terambil": round(tot_pass * 100.0 / max(tot_all, 1), 1),
                    "persen_tajam": round(tot_tajam * 100.0 / max(tot_all, 1), 1),
                    "persen_soft": round(tot_soft * 100.0 / max(tot_all, 1), 1),
                    "persen_ditolak": round(tot_rej * 100.0 / max(tot_all, 1), 1),
                    "skor_sebelum": round(float(valid["quality_score"].mean()), 1) if len(valid) else 0.0,
                    "skor_sesudah": round(float(valid_pass["quality_score"].mean()), 1) if len(valid_pass) else 0.0,
                    "jumlah_folder": len(df_s),
                },
                "rejection_breakdown": {
                    "TOLAK_BLUR_PARAH": int((df_a["status"] == "TOLAK_BLUR_PARAH").sum()),
                    "TOLAK_MOTION_BLUR": int((df_a["status"] == "TOLAK_MOTION_BLUR").sum()),
                    "TOLAK_PENCAHAYAAN": int((df_a["status"] == "TOLAK_PENCAHAYAAN").sum()),
                    "TOLAK_RESOLUSI": int((df_a["status"] == "TOLAK_RESOLUSI").sum()),
                    "TOLAK_DUPLIKAT": int((df_a["status"] == "TOLAK_DUPLIKAT").sum()),
                    "TOLAK_RUSAK": int((df_a["status"] == "TOLAK_RUSAK").sum()),
                },
                "folders": sorted(df_s["Folder_Kelas"].tolist()),
                "table": before_after,
                "charts": charts,
                "zones": self._zone_samples,
                "export_outputs": self._export_outputs,
            }

    def get_records_page(
        self,
        status: str = "ALL",
        folder: str = "ALL",
        search: str = "",
        sort_by: str = "quality_score",
        sort_dir: str = "asc",
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        with self._lock:
            items = [(i, r) for i, r in enumerate(self._records)]
            pass_statuses = get_pass_statuses(
                bool(self._settings.include_soft_jelas) if self._settings else True
            )

        if status == "PASS":
            items = [(i, r) for i, r in items if r.status in pass_statuses]
        elif status == "REJECT":
            items = [(i, r) for i, r in items if r.status not in pass_statuses]
        elif status != "ALL":
            items = [(i, r) for i, r in items if r.status == status]

        if folder != "ALL":
            items = [(i, r) for i, r in items if r.folder_kelas == folder]

        q = search.strip().lower()
        if q:
            items = [
                (i, r)
                for i, r in items
                if q in r.filename.lower() or q in r.folder_kelas.lower() or q in r.alasan.lower()
            ]

        reverse = sort_dir.lower() == "desc"
        valid_sorts = {
            "quality_score",
            "patch_lap_top25",
            "coherence",
            "fft_hf_ratio",
            "tenengrad",
            "filename",
            "status",
        }
        key_attr = sort_by if sort_by in valid_sorts else "quality_score"
        items.sort(key=lambda pair: getattr(pair[1], key_attr), reverse=reverse)

        total = len(items)
        page = max(1, page)
        page_size = min(200, max(10, page_size))
        start = (page - 1) * page_size
        slice_items = items[start : start + page_size]

        rows = [
            {
                "index": idx,
                "filename": r.filename,
                "folder_kelas": r.folder_kelas,
                "status": r.status,
                "alasan": r.alasan,
                "dup_type": r.dup_type,
                "dup_of": r.dup_of,
                "dup_hamming": r.dup_hamming,
                "width": r.width,
                "height": r.height,
                "file_size_kb": r.file_size_kb,
                "quality_score": r.quality_score,
                "lap_var": round(r.lap_var, 1),
                "tenengrad": round(r.tenengrad, 1),
                "patch_lap_top25": round(r.patch_lap_top25, 1),
                "center_lap": round(r.center_lap, 1),
                "back_focus_ratio": round(r.back_focus_ratio, 1),
                "coherence": round(r.coherence, 3),
                "lap_ten_ratio": round(r.lap_ten_ratio, 4),
                "fft_hf_ratio": round(r.fft_hf_ratio, 4),
            }
            for idx, r in slice_items
        ]
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, (total + page_size - 1) // page_size),
            "rows": rows,
        }

    def get_record_filepath(self, record_index: int) -> Optional[Path]:
        with self._lock:
            if 0 <= record_index < len(self._records):
                return Path(self._records[record_index].filepath)
        return None

    def get_chart_path(self, chart_key: str) -> Optional[Path]:
        with self._lock:
            return self._chart_paths.get(chart_key)

    def get_allowed_open_paths(self) -> set[Path]:
        with self._lock:
            allowed: set[Path] = set()
            if self._export_outputs:
                for val in self._export_outputs.values():
                    if val:
                        allowed.add(Path(val).resolve())
            if self._dataset:
                allowed.add(self._dataset.base_out.resolve())
            return allowed

    # =========================================================================
    # MANAJEMEN RIWAYAT PENGOLAHAN PERSISTEN
    # =========================================================================
    def list_history(self, limit: int = 100) -> List[Dict[str, Any]]:
        return self.history.list_runs(limit=limit)

    def load_from_history(self, run_id: str) -> Optional[Dict[str, Any]]:
        if self.is_running():
            raise RuntimeError("Tidak dapat memuat riwayat saat proses sedang berjalan.")
        payload = self.history.load_run(run_id)
        if not payload:
            return None

        ds_raw = payload["dataset"]
        records = [ImageAudit(**r) for r in payload.get("records", [])]
        raw_settings = dict(payload["settings"])
        raw_settings.setdefault("include_soft_jelas", True)
        raw_settings.setdefault("rename_by_zone", True)
        raw_settings.setdefault("save_before_archive", True)
        raw_settings.setdefault("custom_min_center_lap", 12.0)
        raw_settings.setdefault("dedup_scope", "per_folder")
        settings = RunSettings(**raw_settings)
        df_audit, df_summary = build_audit_and_summary(
            records,
            include_soft_jelas=settings.include_soft_jelas,
        )
        cfg = payload["cfg"]
        cfg.setdefault("include_soft_jelas", settings.include_soft_jelas)
        chart_paths = {k: Path(v) for k, v in payload.get("chart_paths", {}).items()}
        results_stored = payload.get("results", {})
        export_outputs = results_stored.get("export_outputs")

        base_out_p = Path(ds_raw["base_out"])
        dataset = ResolvedDataset(
            source_path=Path(ds_raw["source_path"]),
            input_path=Path(ds_raw["input_path"]),
            base_out=base_out_p,
            output_path=Path(ds_raw["output_path"]),
            before_path=Path(ds_raw.get("before_path", base_out_p / "sebelum_hasil")),
            reject_path=Path(ds_raw["reject_path"]),
            report_path=Path(ds_raw["report_path"]),
            dataset_name=ds_raw["dataset_name"],
            is_archive_input=bool(ds_raw.get("is_archive_input", False)),
            images=[(Path(r.filepath), r.folder_kelas) for r in records],
            group_counts=ds_raw.get("group_counts", {}),
        )

        created_at = payload.get("created_at", "")
        elapsed = float(payload.get("elapsed_sec", 0.0))
        tot_all = len(records)
        pass_statuses = get_pass_statuses(settings.include_soft_jelas)
        tot_pass = sum(1 for r in records if r.status in pass_statuses)

        with self._lock:
            self._active_run_id = run_id
            self._dataset = dataset
            self._records = records
            self._df_audit = df_audit
            self._df_summary = df_summary
            self._settings = settings
            self._cfg = cfg
            self._chart_paths = chart_paths
            self._zone_samples = results_stored.get("zones", {})
            self._export_outputs = export_outputs
            self._state.update(
                {
                    "status": "done",
                    "job_type": "analyze",
                    "run_id": run_id,
                    "phase": "done",
                    "phase_label": "Riwayat Dimuat",
                    "current": tot_all,
                    "total": tot_all,
                    "percent": 100.0,
                    "message": f"Riwayat [{created_at}] — {dataset.dataset_name}: {tot_pass:,}/{tot_all:,} citra layak terambil.",
                    "speed": 0.0,
                    "elapsed_sec": elapsed,
                    "eta_sec": 0.0,
                    "error": None,
                    "has_results": True,
                    "has_export": bool(export_outputs),
                    "updated_at": time.time(),
                }
            )
        return self.get_results()

    def restore_latest_history(self) -> Optional[Dict[str, Any]]:
        runs = self.history.list_runs(limit=1)
        if not runs:
            return None
        return self.load_from_history(runs[0]["run_id"])

    def delete_history(self, run_id: str) -> bool:
        return self.history.delete_run(run_id)

    def clear_history(self) -> None:
        self.history.clear_all()

    def set_include_soft_jelas(self, include_soft: bool) -> Optional[Dict[str, Any]]:
        """Perbarui secara instan apakah foto Soft Jelas ikut diambil tanpa memindai ulang citra."""
        with self._lock:
            if self._state["status"] == "running" or not self._records or not self._settings or not self._cfg:
                return None
            self._settings.include_soft_jelas = bool(include_soft)
            self._cfg["include_soft_jelas"] = bool(include_soft)
            df_audit, df_summary = build_audit_and_summary(
                self._records,
                include_soft_jelas=bool(include_soft),
            )
            self._df_audit = df_audit
            self._df_summary = df_summary
            run_id = self._active_run_id
            cfg_copy = dict(self._cfg)

        if run_id:
            chart_dir = self.history.run_charts_dir(run_id)
            chart_paths = generate_all_charts(
                df_audit,
                df_summary,
                cfg_copy,
                save_dir=chart_dir,
                include_soft_jelas=bool(include_soft),
            )
            with self._lock:
                self._chart_paths = chart_paths
        return self.get_results()

