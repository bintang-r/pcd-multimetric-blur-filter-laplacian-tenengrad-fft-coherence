# PCD Multi-Metric Blur Filter (Laplacian, Tenengrad, ROI Patch, Coherence & 2D FFT)

Aplikasi **Desktop Lokal (Native Windows GUI — tanpa server/API)** untuk menyeleksi dan membersihkan dataset **Pengolahan Citra Digital (PCD)** dari foto **blur parah**, **motion blur / tersapu**, **pencahayaan ekstrem**, **resolusi terlalu kecil**, **file korup**, dan opsional **duplikat**, sambil tetap mempertahankan foto agak *soft* atau *bokeh* yang objek utamanya masih jelas dilihat (**Mode `AMBIL_SEMUA`** — tanpa pemotongan kuota antar kelas).

## Tampilan Aplikasi Desktop

### 1. Panel Input ZIP/Folder, Progress Bar & Ringkasan Tabel
![Tampilan Utama Desktop — Ringkasan & Tabel](docs/screenshots/desktop_ringkasan.png)

### 2. Grafik Diagnostik Hasil Seleksi (5 Grafik)
![Tampilan Desktop — Grafik Diagnostik](docs/screenshots/desktop_grafik.png)

### 3. Pratinjau 3-Zona (Ditolak, Soft Terambil, & Tajam)
![Tampilan Desktop — Pratinjau 3-Zona](docs/screenshots/desktop_3zona.png)

### 4. Riwayat Proses Persisten (Tersimpan Antar Sesi)
![Tampilan Desktop — Riwayat Proses](docs/screenshots/desktop_riwayat.png)

## Metode Filterisasi (Fusi 6 Metrik + Keputusan 3-Zona)

Setiap citra dievaluasi secara paralel pada resolusi proporsional (*aspect-preserving*, sisi terpanjang `320 px`) menggunakan 6 metrik saling melengkapi:

1. **Variance of Laplacian** — mengukur energi tepi orde-2 global.
2. **Tenengrad (Sobel Gradient Energy)** — mengukur kekuatan gradien tepi global.
3. **ROI Patch Sharpness Top-25% (Grid 4×4)** — mengambil rata-rata 4 patch tertajam agar foto berlatar *bokeh* tetap terambil.
4. **Structure Tensor Coherence** — mendeteksi *motion blur* / sapuan searah dengan *guard* agar tekstur garis sejajar tidak salah ditolak.
5. **Rasio Laplacian / Tenengrad** — membedakan citra tersapu (*smeared*) dari tepi tajam sejati.
6. **2D FFT High-Frequency Energy Ratio (Hann Window)** — mengukur proporsi energi detail frekuensi tinggi di domain frekuensi.
7. *(Opsional)* **Deduplikasi MD5 + 64-bit Perceptual dHash (LSH 4-band)** per folder/kelas.

Hasil dipetakan ke **3 Zona Keputusan**:
- **`LOLOS_TAJAM`** → Tajam & jelas (**Terambil**).
- **`LOLOS_SOFT_JELAS`** → Agak *soft* / *bokeh* namun objek tetap jelas (**Tetap Terambil**).
- **`TOLAK_*`** → Blur parah, *motion blur*, gelap/silau ekstrem, resolusi kecil, duplikat, atau korup (**Ditolak / Karantina**).

## Fitur Aplikasi Desktop

- **100% Desktop Native (Tanpa Server / Browser / API):** langsung dijalankan dengan `python run.py` atau klik 2x `start.bat`.
- **Input File ZIP atau Folder:** mendukung file `.zip` / `.rar` / `.7z` maupun folder gambar bertingkat langsung lewat dialog pilih file/folder native Windows.
- **Progress Bar Real-Time:** menampilkan fase proses (`Ekstraksi Arsip`, `Pemindaian Folder`, `Analisis 6-Metrik`, `Pembuatan Grafik`, `Ekspor`), jumlah file terproses, kecepatan (`file/dtk`), waktu berjalan, estimasi sisa waktu (ETA), dan tombol **Hentikan Proses**.
- **5 Grafik Diagnostik Langsung di Dalam Jendela Aplikasi:**
  1. Ringkasan Total Sebelum vs Sesudah & Persentase (Bar + Donut).
  2. Perbandingan Sebelum, Terambil & Ditolak per Folder/Kelas.
  3. Komposisi Status 3-Zona.
  4. Peta Sebaran Multi-Metrik Ketajaman (Defocus & Motion Blur).
  5. Distribusi Skor Kualitas (0–100) Sebelum vs Sesudah.
- **Pratinjau 3-Zona & Eksplorasi Audit Data:** galeri thumbnail interaktif + jendela inspeksi foto resolusi penuh beserta nilai 6 metrik.
- **Riwayat Pengolahan Persisten (SQLite):** setiap sesi analisis & ekspor otomatis tersimpan beserta 5 grafik dan data auditnya. Saat aplikasi dibuka ulang, sesi terakhir otomatis dimuat kembali dan seluruh riwayat sebelumnya dapat dibuka kembali dari tab **Riwayat Proses**.
- **Kontrol Soft Jelas & Penamaan Otomatis Berurutan:** dilengkapi checkbox **Ambil foto Soft Jelas (`LOLOS_SOFT_JELAS`)** (default aktif, dapat diubah langsung tanpa pindai ulang) serta checkbox penamaan otomatis berurutan per folder/kelas dengan format `<jenis>_<urutan_jenis>_<urutan_total_folder>` (contoh: `tajam_001_001.jpg`, `tajam_002_002.jpg`, `soft_jelas_001_003.jpg`, `soft_jelas_002_004.jpg`) agar jumlah jenis dan total file per folder langsung terbaca.
- **Ekspor Terstandar Non-Destruktif:** file asli tidak pernah diubah; menghasilkan 3 arsip utama (**`hasil_seleksi.zip`**, **`sebelum_hasil.zip`**, **`ditolak.zip`**) dan/atau versi foldernya, lengkap dengan folder **`laporan_seleksi/`** (`detail_audit_semua_foto.csv` termasuk mapping `exported_rel_path`, `ringkasan_per_folder.csv`, `ringkasan_seleksi.json`, `laporan_total_sebelum_sesudah.txt`, 5 grafik PNG, dan 3 contact sheet PNG).

## Struktur Proyek

```text
.
├── app/
│   ├── config.py               # Preset Toleran/Sedang/Ketat/Custom & konfigurasi
│   ├── core/
│   │   ├── archive.py          # Ekstraksi arsip aman + cache (.extract_done) & pemindaian gambar
│   │   ├── metrics.py          # Mesin 6-metrik ketajaman, keputusan 3-zona & deduplikasi MD5/dHash
│   │   ├── visualization.py    # Generator 5 grafik diagnostik & 3-zona contact sheet
│   │   └── exporter.py         # Ekspor multi-thread (ZIP/Folder) & laporan audit
│   ├── services/
│   │   ├── history_store.py    # Penyimpanan riwayat persisten (SQLite + JSON + grafik per sesi)
│   │   └── job_manager.py      # Eksekusi latar belakang, pelacakan progres & pembatalan
│   └── gui/
│       ├── theme.py            # Tema visual desktop & Windows DPI awareness
│       ├── inspector.py        # Popup inspeksi citra/grafik penuh & buka Explorer
│       └── main_window.py      # Jendela desktop utama (input, progress bar, tabel, grafik, 3-zona)
├── tests/
│   └── test_metrics_and_pipeline.py
├── run.py                      # Entry point aplikasi desktop
├── start.bat                   # Launcher 1-klik Windows (pythonw)
└── requirements.txt
```

## Cara Menjalankan

1. Pastikan dependensi Python terpasang:
   ```bash
   pip install -r requirements.txt
   ```
2. Jalankan aplikasi desktop:
   ```bash
   python run.py
   ```
   Atau klik dua kali file **`start.bat`**.
3. Pilih file **`.zip`** atau **folder dataset**, atur preset (default: `Toleran`), klik **Mulai Analisis (Dry-Run)** untuk melihat progress bar, tabel, 5 grafik, dan pratinjau 3-zona, lalu klik **Ekspor Hasil & Laporan**.

## Pengujian Otomatis

```bash
python -m unittest discover -s tests -v
```
