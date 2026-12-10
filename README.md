# PCD Multi-Metric Blur Filter (Laplacian, Tenengrad, ROI Patch, Coherence & 2D FFT)

Aplikasi **Desktop Lokal (Native Windows GUI — tanpa server/API)** untuk menyeleksi dan membersihkan dataset **Pengolahan Citra Digital (PCD)** dari foto **blur parah**, **motion blur / tersapu**, **pencahayaan ekstrem**, **resolusi terlalu kecil**, **file korup**, dan opsional **duplikat**, sambil tetap mempertahankan foto agak *soft* atau *bokeh* yang objek utamanya masih jelas dilihat (**Mode `AMBIL_SEMUA`** — tanpa pemotongan kuota antar kelas).

## Tampilan Aplikasi Desktop

### 1. Panel Input ZIP/Folder, Progress Bar & Ringkasan Tabel
![Tampilan Utama Desktop — Ringkasan & Tabel](docs/screenshots/desktop_ringkasan.png)

### 2. Grafik Diagnostik & Analisis Duplikat (6 Grafik)
![Tampilan Desktop — Grafik Diagnostik](docs/screenshots/desktop_grafik.png)

![Tampilan Desktop — Grafik Analisis Duplikat](docs/screenshots/desktop_duplikat.png)

### 3. Pratinjau 3-Zona (Ditolak, Soft Terambil, & Tajam)
![Tampilan Desktop — Pratinjau 3-Zona](docs/screenshots/desktop_3zona.png)

### 4. Riwayat Proses Persisten (Tersimpan Antar Sesi)
![Tampilan Desktop — Riwayat Proses](docs/screenshots/desktop_riwayat.png)

## Metode Filterisasi (Fusi 6 Metrik + Keputusan 3-Zona)

Setiap citra dievaluasi secara paralel pada resolusi proporsional (*aspect-preserving*, sisi terpanjang `320 px`) menggunakan 6 metrik saling melengkapi:

1. **Variance of Laplacian** — mengukur energi tepi orde-2 global.
2. **Tenengrad (Sobel Gradient Energy)** — mengukur kekuatan gradien tepi global.
3. **ROI Patch Sharpness Top-25% (Grid 4×4)** — mengambil rata-rata 4 patch tertajam agar foto berlatar *bokeh* tetap terambil.
4. **Structure Tensor Coherence + Sharp Parallel-Vein Guard** — mendeteksi *motion blur* / sapuan searah sambil melindungi daun padi tajam yang tulang daunnya sejajar agar tetap terambil sebagai `LOLOS_TAJAM`.
5. **Rasio Laplacian / Tenengrad** — membedakan citra tersapu (*smeared*) dari tepi tajam sejati.
6. **2D FFT High-Frequency Energy Ratio (Hann Window)** — mengukur proporsi energi detail frekuensi tinggi di domain frekuensi.
7. **Center-Subject ROI & Back-Focus Guard (`center_lap`, `back_focus_ratio`)** — membandingkan ketajaman area tengah 50%×50% (objek utama) terhadap tepi (latar belakang) agar foto *back-focused* (rumput/latar tepi tajam tetapi daun di tengah buram parah) otomatis ditolak tanpa salah membuang foto bokeh.
8. *(Opsional)* **Deduplikasi MD5 + 64-bit Perceptual dHash (LSH 4-band)** per folder/kelas.

Hasil dipetakan ke **3 Zona Keputusan**:
- **`LOLOS_TAJAM`** → Tajam & jelas (**Terambil**).
- **`LOLOS_SOFT_JELAS`** → Agak *soft* / *bokeh* namun objek tetap jelas (**Tetap Terambil**).
- **`TOLAK_*`** → Blur parah, *motion blur*, gelap/silau ekstrem, resolusi kecil, duplikat, atau korup (**Ditolak / Karantina**).

## Fitur Aplikasi Desktop

- **100% Desktop Native (Tanpa Server / Browser / API):** langsung dijalankan dengan `python run.py` atau klik 2x `start.bat`.
- **Input File ZIP atau Folder:** mendukung file `.zip` / `.rar` / `.7z` maupun folder gambar bertingkat langsung lewat dialog pilih file/folder native Windows.
- **Progress Bar Real-Time:** menampilkan fase proses (`Ekstraksi Arsip`, `Pemindaian Folder`, `Analisis 6-Metrik`, `Pembuatan Grafik`, `Ekspor`), jumlah file terproses, kecepatan (`file/dtk`), waktu berjalan, estimasi sisa waktu (ETA), dan tombol **Hentikan Proses**.
- **6 Grafik Diagnostik & Analisis Duplikat Langsung di Dalam Jendela Aplikasi:**
  1. Ringkasan Total Sebelum vs Sesudah & Persentase (Bar + Donut).
  2. Perbandingan Sebelum, Terambil & Ditolak per Folder/Kelas.
  3. Komposisi Status 3-Zona.
  4. Peta Sebaran Multi-Metrik Ketajaman (Defocus & Motion Blur).
  5. Distribusi Skor Kualitas (0–100) Sebelum vs Sesudah.
  6. **Analisis Deduplikasi (MD5 Eksak vs Near-Duplicate dHash)** — jumlah duplikat per kelas, proporsi unik vs duplikat, dan total ruang penyimpanan (MB) yang dihemat.
- **Deduplikasi Otomatis (Aktif Secara Default):** otomatis membuang foto duplikat eksak (**MD5**) maupun duplikat visual hasil kompres/re-encode (**64-bit Perceptual dHash**) sambil mempertahankan versi yang paling tajam, mendukung cakupan **Per folder/kelas** atau **Lintas seluruh folder**, lengkap dengan laporan pasangan **`daftar_duplikat_dibuang.csv`** dan galeri **Zona 4: Duplikat Dibuang**.
- **Pratinjau 3-Zona & Eksplorasi Audit Data:** galeri thumbnail interaktif + jendela inspeksi foto resolusi penuh beserta nilai 6 metrik.
- **Riwayat Pengolahan Persisten (SQLite):** setiap sesi analisis & ekspor otomatis tersimpan beserta 5 grafik dan data auditnya. Saat aplikasi dibuka ulang, sesi terakhir otomatis dimuat kembali dan seluruh riwayat sebelumnya dapat dibuka kembali dari tab **Riwayat Proses**.
- **Kontrol Soft Jelas, Cutout Latar Putih & Penamaan Otomatis Berurutan:**
  - Checkbox **Ambil foto Soft Jelas (`LOLOS_SOFT_JELAS`)** (default aktif, dapat diubah langsung tanpa pindai ulang).
  - **Perlindungan Cutout Latar Putih:** foto daun yang sudah di-crop berlatar putih bersih dinilai pencahayaan & ketajamannya pada area objek daunnya (tidak salah masuk `TOLAK_PENCAHAYAAN`).
  - Penamaan otomatis berurutan per folder/kelas dengan format **`<jenis>.<urutan_jenis>.<urutan_total_folder>`** (contoh: `tajam.001.001.jpg`, `tajam.002.002.jpg`, `soft.001.003.jpg`, `soft.002.004.jpg`).
- **Ekspor Terstandar Non-Destruktif:** file asli tidak pernah diubah; menghasilkan 3 arsip utama (**`hasil_seleksi.zip`**, **`sebelum_hasil.zip`**, **`ditolak.zip`**) dan/atau versi foldernya, lengkap dengan folder **`laporan_seleksi/`** (`detail_audit_semua_foto.csv` termasuk mapping `exported_rel_path`, `ringkasan_per_folder.csv`, `ringkasan_seleksi.json`, `laporan_total_sebelum_sesudah.txt`, 5 grafik PNG, dan 3 contact sheet PNG).

## Struktur Proyek

```text
.
├── .github/
│   └── workflows/
│       └── build-windows-exe.yml # Auto-build Windows .exe & publikasi GitHub Release
├── app/
│   ├── config.py               # Preset Toleran/Sedang/Ketat/Custom & konfigurasi
│   ├── core/
│   │   ├── archive.py          # Ekstraksi arsip aman + cache (.extract_done) & pemindaian gambar
│   │   ├── metrics.py          # Mesin 6-metrik ketajaman, keputusan 3-zona & deduplikasi MD5/dHash
│   │   ├── visualization.py    # Generator 5 grafik diagnostik & 3-zona contact sheet
│   │   └── exporter.py         # Ekspor multi-thread (hasil_seleksi/sebelum_hasil/ditolak) & laporan
│   ├── services/
│   │   ├── history_store.py    # Penyimpanan riwayat persisten (SQLite + JSON + grafik per sesi)
│   │   └── job_manager.py      # Eksekusi latar belakang, pelacakan progres & pembatalan
│   └── gui/
│       ├── theme.py            # Tema visual desktop & Windows DPI awareness
│       ├── inspector.py        # Popup inspeksi citra/grafik penuh & buka Explorer
│       └── main_window.py      # Jendela desktop utama (input, progress bar, tabel, grafik, 3-zona, riwayat)
├── docs/screenshots/           # Screenshot tampilan aplikasi desktop
├── tests/
│   └── test_metrics_and_pipeline.py
├── FilterCitraMultiMetrik.spec # Konfigurasi PyInstaller untuk compile .exe Windows
├── build_exe.bat               # Script 1-klik compile ke FilterCitraMultiMetrik.exe
├── run.py                      # Entry point aplikasi desktop (mendukung mode .exe & Python)
├── start.bat                   # Launcher 1-klik Windows (pythonw)
├── requirements.txt            # Dependensi runtime
└── requirements-build.txt      # Dependensi build PyInstaller
```

## Cara Download & Menjalankan Aplikasi

### Opsi 1: Download Aplikasi `.exe` Siap Pakai (Windows x64 — Tanpa Install Python)

1. Buka halaman **[Releases](../../releases)** pada repository GitHub ini.
2. Pada rilis terbaru (misal `v2.0.0`), unduh salah satu file di bagian **Assets**:
   - **`FilterCitraMultiMetrik.exe`** (langsung jalankan), atau
   - **`FilterCitraMultiMetrik-Windows-x64.zip`** (ekstrak terlebih dahulu, lalu jalankan `FilterCitraMultiMetrik.exe`).
3. Klik dua kali **`FilterCitraMultiMetrik.exe`**.
   > **Catatan Windows SmartScreen:** Karena aplikasi ini belum memiliki sertifikat digital berbayar (*code signing*), Windows Defender SmartScreen mungkin menampilkan peringatan *"Windows protected your PC"*. Klik **More info** → **Run anyway**.
4. Saat berjalan sebagai `.exe`, folder `.work_cache/` (termasuk database riwayat `history.db` dan cache grafik) otomatis tersimpan di folder yang sama dengan file `.exe` sehingga riwayat tetap aman saat aplikasi ditutup dan dibuka kembali.

---

### Opsi 2: Menjalankan dari Source Code Python

1. Pastikan Python 3.10+ terpasang, lalu instal dependensi:
   ```bash
   pip install -r requirements.txt
   ```
2. Jalankan aplikasi desktop:
   ```bash
   python run.py
   ```
   Atau klik dua kali file **`start.bat`**.
3. Pilih file **`.zip`** atau **folder dataset**, atur preset (default: `Toleran`) & checkbox **Ambil foto Soft Jelas** / **Nama urut**, klik **Mulai Analisis (Dry-Run)** untuk melihat progress bar, tabel, 5 grafik, dan pratinjau 3-zona, lalu klik **Ekspor Hasil & Laporan**.

---

## Cara Compile Sendiri Menjadi `.exe` (Windows)

### Cara Cepat (1 Klik di Windows)
1. Pastikan Python & `pip` sudah terpasang di laptop Windows Anda.
2. Klik dua kali file **`build_exe.bat`** di folder root proyek.
3. Script otomatis menginstal `PyInstaller` (jika belum ada), menjalankan build dari `FilterCitraMultiMetrik.spec`, dan membuka folder **`dist\`**.
4. File aplikasi siap pakai tersedia di:
   ```text
   dist\FilterCitraMultiMetrik.exe
   ```

### Cara Manual via Terminal / PowerShell
```powershell
# 1. Instal dependensi aplikasi + PyInstaller
pip install -r requirements-build.txt

# 2. Compile menjadi 1 file executable Windows (tanpa jendela console)
python -m PyInstaller --clean --noconfirm FilterCitraMultiMetrik.spec
```
Hasil kompilasi akan berada di **`dist/FilterCitraMultiMetrik.exe`** dan dapat langsung dibagikan/dipindahkan ke komputer Windows lain tanpa perlu menginstal Python.

### Auto-Build & Rilis Download Otomatis via GitHub Actions
Repository ini sudah dilengkapi workflow [`.github/workflows/build-windows-exe.yml`](.github/workflows/build-windows-exe.yml):
- **Build & Publish ke halaman Releases otomatis:** cukup buat dan push tag versi:
  ```bash
  git tag v2.0.0
  git push origin v2.0.0
  ```
  GitHub Actions akan otomatis menjalankan pengujian, mem-build `FilterCitraMultiMetrik.exe` & `FilterCitraMultiMetrik-Windows-x64.zip`, lalu menerbitkannya ke halaman **Releases** agar langsung bisa di-download.
- **Build manual tanpa tag:** buka tab **Actions → Build Windows Desktop EXE → Run workflow**, lalu unduh hasil build dari bagian **Artifacts**.

## Pengujian Otomatis

```bash
python -m unittest discover -s tests -v
```
