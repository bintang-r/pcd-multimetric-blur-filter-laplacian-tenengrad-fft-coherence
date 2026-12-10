"""Pengujian end-to-end aplikasi desktop: ekstraksi ZIP, 6-metrik blur, grafik, ekspor, & smoke test GUI."""

from __future__ import annotations

import time
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageFilter

from app.config import RunSettings
from app.core.metrics import evaluate_single_image
from app.gui.main_window import FilterCitraApp
from app.services.job_manager import JobManager


def _make_synthetic_dataset(root: Path) -> Path:
    """Buat dataset sintetis berisi citra tajam, blur parah, gelap, kecil, dan korup."""
    rng = np.random.default_rng(42)

    cls_a = root / "Kelas_Sehat"
    cls_b = root / "Kelas_Hama"
    cls_a.mkdir(parents=True, exist_ok=True)
    cls_b.mkdir(parents=True, exist_ok=True)

    # 1) Citra tajam (pola tekstur kaya frekuensi tinggi)
    for i in range(4):
        arr = rng.integers(30, 230, size=(320, 320, 3), dtype=np.uint8)
        arr[::16, :, :] = 240
        arr[:, ::16, :] = 20
        Image.fromarray(arr).save(cls_a / f"tajam_{i}.jpg", quality=95)

    # 2) Citra blur parah namun tetap punya kontras besar (2 blok kontras di-blur berat)
    scene = np.full((320, 320, 3), 40, dtype=np.uint8)
    scene[:, 160:, :] = 210
    blur_img = Image.fromarray(scene).filter(ImageFilter.GaussianBlur(radius=35))
    blur_img.save(cls_a / "blur_parah.jpg", quality=90)

    # 3) Citra terlalu gelap
    dark = np.full((320, 320, 3), 4, dtype=np.uint8)
    Image.fromarray(dark).save(cls_b / "gelap.jpg", quality=90)

    # 4) Citra resolusi terlalu kecil
    tiny = rng.integers(30, 220, size=(32, 32, 3), dtype=np.uint8)
    Image.fromarray(tiny).save(cls_b / "kecil.jpg", quality=90)

    # 5) Citra tajam di kelas B
    for i in range(3):
        arr = rng.integers(25, 235, size=(300, 360, 3), dtype=np.uint8)
        arr[::12, :, 1] = 220
        Image.fromarray(arr).save(cls_b / f"tajam_b_{i}.jpg", quality=95)

    # 6) File korup
    (cls_b / "korup.jpg").write_bytes(b"not-a-valid-jpeg-file")

    zip_path = root.parent / "dataset_uji.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for p in sorted(root.rglob("*")):
            if p.is_file():
                zf.write(p, arcname=p.relative_to(root).as_posix())
    return zip_path


class TestDesktopMultiMetricPipeline(unittest.TestCase):
    def test_single_image_classification(self) -> None:
        with TemporaryDirectory() as tmp:
            ds_dir = Path(tmp) / "raw"
            _make_synthetic_dataset(ds_dir)
            cfg = RunSettings(input_source=str(ds_dir)).build_filter_cfg()

            sharp_rec = evaluate_single_image((ds_dir / "Kelas_Sehat" / "tajam_0.jpg", "Kelas_Sehat"), ds_dir, cfg)
            blur_rec = evaluate_single_image((ds_dir / "Kelas_Sehat" / "blur_parah.jpg", "Kelas_Sehat"), ds_dir, cfg)
            dark_rec = evaluate_single_image((ds_dir / "Kelas_Hama" / "gelap.jpg", "Kelas_Hama"), ds_dir, cfg)
            tiny_rec = evaluate_single_image((ds_dir / "Kelas_Hama" / "kecil.jpg", "Kelas_Hama"), ds_dir, cfg)
            corrupt_rec = evaluate_single_image((ds_dir / "Kelas_Hama" / "korup.jpg", "Kelas_Hama"), ds_dir, cfg)

            self.assertIn(sharp_rec.status, {"LOLOS_TAJAM", "LOLOS_SOFT_JELAS"})
            self.assertIn(blur_rec.status, {"TOLAK_BLUR_PARAH", "TOLAK_MOTION_BLUR"})
            self.assertEqual(dark_rec.status, "TOLAK_PENCAHAYAAN")
            self.assertEqual(tiny_rec.status, "TOLAK_RESOLUSI")
            self.assertEqual(corrupt_rec.status, "TOLAK_RUSAK")

    def test_zip_analyze_and_export_via_job_manager(self) -> None:
        with TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            raw_dir = tmp_dir / "raw"
            zip_path = _make_synthetic_dataset(raw_dir)
            out_dir = tmp_dir / "output"
            cache_dir = tmp_dir / "cache"

            mgr = JobManager(cache_root=cache_dir)
            settings = RunSettings(
                input_source=str(zip_path),
                output_base_dir=str(out_dir),
                export_format="zip",
                save_rejected=True,
                workers=4,
            )
            mgr.start_analysis(settings)

            for _ in range(150):
                st = mgr.get_status()
                if st["status"] in ("done", "error", "cancelled"):
                    break
                time.sleep(0.1)

            self.assertEqual(st["status"], "done", msg=st.get("error"))
            self.assertTrue(st["has_results"])

            res = mgr.get_results()
            self.assertIsNotNone(res)
            assert res is not None
            self.assertEqual(res["kpi"]["total_sebelum"], 11)
            self.assertEqual(res["kpi"]["total_terambil"], 7)
            self.assertEqual(res["kpi"]["total_ditolak"], 4)
            self.assertEqual(len(res["charts"]), 5)
            for ch in res["charts"]:
                self.assertTrue(Path(ch["path"]).exists())

            page = mgr.get_records_page(status="ALL", page=1, page_size=20)
            self.assertEqual(page["total"], 11)

            # Ekspor hasil ZIP + karantina + laporan
            mgr.start_export({"export_format": "zip"})
            for _ in range(150):
                st = mgr.get_status()
                if st["status"] in ("done", "error", "cancelled"):
                    break
                time.sleep(0.1)
            self.assertEqual(st["status"], "done", msg=st.get("error"))

            res2 = mgr.get_results()
            assert res2 is not None
            exp_out = res2["export_outputs"]
            self.assertTrue(Path(exp_out["output_zip"]).exists())
            self.assertTrue(Path(exp_out["reject_zip"]).exists())
            report_dir = Path(exp_out["report_dir"])
            self.assertTrue((report_dir / "detail_audit_semua_foto.csv").exists())
            self.assertTrue((report_dir / "ringkasan_seleksi.json").exists())
            self.assertTrue((report_dir / "laporan_total_sebelum_sesudah.txt").exists())
            self.assertTrue((report_dir / "grafik_01_ringkasan_total_persentase.png").exists())

    def test_desktop_gui_smoke_initialization(self) -> None:
        with TemporaryDirectory() as tmp:
            app = FilterCitraApp(cache_root=Path(tmp) / "cache")
            try:
                app.withdraw()
                app.update_idletasks()
                self.assertIn("Filterisasi Citra Digital", app.title())
            finally:
                app.destroy()

    def test_history_persistence_across_restarts(self) -> None:
        with TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            raw_dir = tmp_dir / "raw"
            zip_path = _make_synthetic_dataset(raw_dir)
            out_dir = tmp_dir / "output"
            cache_dir = tmp_dir / "cache"

            # Sesi 1: Analisis + Ekspor
            mgr1 = JobManager(cache_root=cache_dir)
            mgr1.start_analysis(
                RunSettings(
                    input_source=str(zip_path),
                    output_base_dir=str(out_dir),
                    export_format="zip",
                    workers=4,
                )
            )
            for _ in range(150):
                st = mgr1.get_status()
                if st["status"] in ("done", "error", "cancelled"):
                    break
                time.sleep(0.1)
            self.assertEqual(st["status"], "done", msg=st.get("error"))

            mgr1.start_export({"export_format": "zip"})
            for _ in range(150):
                st = mgr1.get_status()
                if st["status"] in ("done", "error", "cancelled"):
                    break
                time.sleep(0.1)
            self.assertEqual(st["status"], "done", msg=st.get("error"))

            # Sesi 2: Simulasi aplikasi ditutup lalu dibuka kembali (JobManager baru)
            mgr2 = JobManager(cache_root=cache_dir)
            runs = mgr2.list_history()
            self.assertEqual(len(runs), 1)
            self.assertTrue(runs[0]["exported"])
            self.assertEqual(runs[0]["total_sebelum"], 11)
            self.assertEqual(runs[0]["total_terambil"], 7)

            restored = mgr2.restore_latest_history()
            self.assertIsNotNone(restored)
            assert restored is not None
            self.assertEqual(restored["kpi"]["total_sebelum"], 11)
            self.assertEqual(len(restored["charts"]), 5)
            for ch in restored["charts"]:
                self.assertTrue(Path(ch["path"]).exists())
            self.assertIsNotNone(restored["export_outputs"])
            self.assertEqual(mgr2.get_records_page(status="ALL")["total"], 11)

            # Hapus riwayat
            self.assertTrue(mgr2.delete_history(runs[0]["run_id"]))
            self.assertEqual(len(mgr2.list_history()), 0)


if __name__ == "__main__":
    unittest.main()
