@echo off
setlocal
cd /d "%~dp0"

echo ========================================================================
echo   Build Windows EXE - Filterisasi Citra Digital Multi-Metrik
echo ========================================================================

python -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
    echo [1/3] Menginstal dependensi build ^(PyInstaller^)...
    python -m pip install -r requirements-build.txt
    if errorlevel 1 (
        echo Gagal menginstal PyInstaller. Pastikan Python ^& pip aktif di PATH.
        pause
        exit /b 1
    )
)

echo [2/3] Mengompilasi FilterCitraMultiMetrik.exe...
python -m PyInstaller --clean --noconfirm FilterCitraMultiMetrik.spec
if errorlevel 1 (
    echo Build gagal! Periksa log error di atas.
    pause
    exit /b 1
)

echo [3/3] Selesai! File aplikasi tersedia di:
echo       %cd%\dist\FilterCitraMultiMetrik.exe
echo ========================================================================
explorer "%cd%\dist"
pause
