"""Pengujian end-to-end aplikasi desktop: ekstraksi ZIP, 6-metrik blur, grafik, ekspor, & smoke test GUI."""

from __future__ import annotations

import time
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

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

    # 1a) Duplikat eksak (MD5 identik dari tajam_0.jpg) & near-duplicate re-encode (dHash)
    (cls_a / "tajam_0_dup_md5.jpg").write_bytes((cls_a / "tajam_0.jpg").read_bytes())
    with Image.open(cls_a / "tajam_1.jpg") as im_dup:
        im_dup.save(cls_a / "tajam_1_dup_dhash.jpg", quality=72)

    # 1b) Citra agak soft tapi masih jelas (LOLOS_SOFT_JELAS)
    soft_im = Image.new("RGB", (320, 320), (65, 95, 55))
    d = ImageDraw.Draw(soft_im)
    for k in range(20, 300, 32):
        d.line([(k, 10), (k, 310)], fill=(120, 195, 70), width=10)
        d.line([(10, k), (310, k)], fill=(180, 150, 60), width=10)
    soft_im.filter(ImageFilter.GaussianBlur(radius=1.0)).save(cls_a / "soft_jelas_a.jpg", quality=92)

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

            # Uji kasus back-focused (tepi/latar rumput tajam, objek tengah buram parah -> HARUS DITOLAK)
            bf_arr = np.full((320, 320, 3), 120, dtype=np.uint8)
            rng = np.random.default_rng(7)
            bf_arr[:55, :, :] = rng.integers(10, 245, size=(55, 320, 3), dtype=np.uint8)
            bf_arr[-50:, :, :] = rng.integers(10, 245, size=(50, 320, 3), dtype=np.uint8)
            bf_center = Image.fromarray(np.full((215, 320, 3), [105, 145, 95], dtype=np.uint8))
            bf_center = bf_center.filter(ImageFilter.GaussianBlur(radius=14))
            bf_arr[55:270, :, :] = np.asarray(bf_center)
            bf_path = ds_dir / "Kelas_Sehat" / "back_focused.jpg"
            Image.fromarray(bf_arr).save(bf_path, quality=92)

            bf_rec = evaluate_single_image((bf_path, "Kelas_Sehat"), ds_dir, cfg)
            self.assertEqual(bf_rec.status, "TOLAK_BLUR_PARAH")
            self.assertGreater(bf_rec.back_focus_ratio, 8.0)

            # Uji foto daun ter-crop berlatar putih bersih (>85% putih) -> HARUS LOLOS (bukan TOLAK_PENCAHAYAAN)
            wb_im = Image.new("RGB", (320, 320), (255, 255, 255))
            wb_d = ImageDraw.Draw(wb_im)
            wb_d.polygon([(145, 25), (175, 25), (185, 295), (135, 295)], fill=(68, 152, 48))
            for y_v in range(30, 290, 10):
                wb_d.line([(142, y_v), (178, y_v)], fill=(140, 200, 85), width=2)
            wb_d.ellipse([150, 130, 170, 160], fill=(120, 70, 30))
            wb_path = ds_dir / "Kelas_Sehat" / "white_bg_crop.jpg"
            wb_im.save(wb_path, quality=95)
            wb_rec = evaluate_single_image((wb_path, "Kelas_Sehat"), ds_dir, cfg)
            self.assertTrue(wb_rec.is_white_bg_crop)
            self.assertIn(wb_rec.status, {"LOLOS_TAJAM", "LOLOS_SOFT_JELAS"})

            # Uji foto putih polos tanpa objek -> HARUS DITOLAK TOLAK_PENCAHAYAAN
            blank_path = ds_dir / "Kelas_Sehat" / "blank_white.jpg"
            Image.new("RGB", (320, 320), (254, 254, 254)).save(blank_path, quality=95)
            blank_rec = evaluate_single_image((blank_path, "Kelas_Sehat"), ds_dir, cfg)
            self.assertEqual(blank_rec.status, "TOLAK_PENCAHAYAAN")

            # Uji daun padi tajam bertulang vertikal sejajar (coherence tinggi tapi tajam) -> HARUS LOLOS_TAJAM
            vein_im = Image.new("RGB", (320, 320), (45, 75, 35))
            vd = ImageDraw.Draw(vein_im)
            for x_v in range(110, 210, 4):
                col = (95, 170, 50) if (x_v % 8 == 0) else (165, 210, 85)
                vd.line([(x_v, 0), (x_v, 320)], fill=col, width=2)
            vd.ellipse([148, 90, 162, 118], fill=(110, 50, 20))
            vein_path = ds_dir / "Kelas_Sehat" / "sharp_parallel_veins.jpg"
            vein_im.save(vein_path, quality=95)
            vein_rec = evaluate_single_image((vein_path, "Kelas_Sehat"), ds_dir, cfg)
            self.assertIn(vein_rec.status, {"LOLOS_TAJAM", "LOLOS_SOFT_JELAS"})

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
            self.assertEqual(res["kpi"]["total_sebelum"], 14)
            self.assertEqual(res["kpi"]["total_terambil"], 8)
            self.assertEqual(res["kpi"]["lolos_soft"], 1)
            self.assertEqual(res["kpi"]["total_ditolak"], 6)
            self.assertEqual(res["dedup_summary"]["total_duplikat"], 2)
            self.assertEqual(res["dedup_summary"]["duplikat_md5"], 1)
            self.assertEqual(res["dedup_summary"]["duplikat_dhash"], 1)
            self.assertEqual(len(res["charts"]), 6)
            for ch in res["charts"]:
                self.assertTrue(Path(ch["path"]).exists())

            page = mgr.get_records_page(status="ALL", page=1, page_size=20)
            self.assertEqual(page["total"], 14)

            # Ekspor dengan Soft Jelas AKTIF + penamaan otomatis tajam_001 / soft_jelas_001
            mgr.start_export(
                {
                    "export_format": "zip",
                    "include_soft_jelas": True,
                    "rename_by_zone": True,
                    "save_before_archive": True,
                }
            )
            for _ in range(150):
                st = mgr.get_status()
                if st["status"] in ("done", "error", "cancelled"):
                    break
                time.sleep(0.1)
            self.assertEqual(st["status"], "done", msg=st.get("error"))

            res2 = mgr.get_results()
            assert res2 is not None
            exp_out = res2["export_outputs"]
            out_zip = Path(exp_out["output_zip"])
            before_zip = Path(exp_out["before_zip"])
            rej_zip = Path(exp_out["reject_zip"])

            self.assertEqual(out_zip.name, "hasil_seleksi.zip")
            self.assertEqual(before_zip.name, "sebelum_hasil.zip")
            self.assertEqual(rej_zip.name, "ditolak.zip")
            self.assertTrue(out_zip.exists())
            self.assertTrue(before_zip.exists())
            self.assertTrue(rej_zip.exists())

            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("Kelas_Sehat/tajam.001.001.jpg", names)
                self.assertIn("Kelas_Sehat/tajam.004.004.jpg", names)
                self.assertIn("Kelas_Sehat/soft.001.005.jpg", names)
                self.assertIn("Kelas_Hama/tajam.001.001.jpg", names)
                self.assertIn("Kelas_Hama/tajam.003.003.jpg", names)
                self.assertEqual(len(names), 8)

            with zipfile.ZipFile(before_zip, "r") as zf:
                self.assertEqual(len(zf.namelist()), 14)

            # Uji mematikan checkbox Soft Jelas -> hanya tajam yang masuk hasil_seleksi.zip
            updated = mgr.set_include_soft_jelas(False)
            assert updated is not None
            self.assertEqual(updated["kpi"]["total_terambil"], 7)
            self.assertEqual(updated["kpi"]["total_ditolak"], 7)

            mgr.start_export(
                {
                    "export_format": "zip",
                    "include_soft_jelas": False,
                    "rename_by_zone": True,
                    "save_before_archive": True,
                }
            )
            for _ in range(150):
                st = mgr.get_status()
                if st["status"] in ("done", "error", "cancelled"):
                    break
                time.sleep(0.1)
            self.assertEqual(st["status"], "done", msg=st.get("error"))

            with zipfile.ZipFile(out_zip, "r") as zf:
                names_no_soft = set(zf.namelist())
                self.assertIn("Kelas_Sehat/tajam.001.001.jpg", names_no_soft)
                self.assertIn("Kelas_Sehat/tajam.004.004.jpg", names_no_soft)
                self.assertFalse(any("soft." in n for n in names_no_soft))
                self.assertEqual(len(names_no_soft), 7)

            with zipfile.ZipFile(rej_zip, "r") as zf:
                rej_names = set(zf.namelist())
                self.assertTrue(any(n.startswith("SOFT_JELAS_TIDAK_DIAMBIL/") for n in rej_names))

            report_dir = Path(exp_out["report_dir"])
            self.assertTrue((report_dir / "detail_audit_semua_foto.csv").exists())
            self.assertTrue((report_dir / "daftar_duplikat_dibuang.csv").exists())
            self.assertTrue((report_dir / "ringkasan_seleksi.json").exists())
            self.assertTrue((report_dir / "laporan_total_sebelum_sesudah.txt").exists())
            self.assertTrue((report_dir / "grafik_01_ringkasan_total_persentase.png").exists())
            self.assertTrue((report_dir / "grafik_06_analisis_duplikat.png").exists())
            self.assertTrue((report_dir / "sampel_04_duplikat_dibuang.png").exists())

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
            self.assertEqual(runs[0]["total_sebelum"], 14)
            self.assertEqual(runs[0]["total_terambil"], 8)

            restored = mgr2.restore_latest_history()
            self.assertIsNotNone(restored)
            assert restored is not None
            self.assertEqual(restored["kpi"]["total_sebelum"], 14)
            self.assertEqual(len(restored["charts"]), 6)
            for ch in restored["charts"]:
                self.assertTrue(Path(ch["path"]).exists())
            self.assertIsNotNone(restored["export_outputs"])
            self.assertEqual(mgr2.get_records_page(status="ALL")["total"], 14)

            # Hapus riwayat
            self.assertTrue(mgr2.delete_history(runs[0]["run_id"]))
            self.assertEqual(len(mgr2.list_history()), 0)


if __name__ == "__main__":
    unittest.main()
