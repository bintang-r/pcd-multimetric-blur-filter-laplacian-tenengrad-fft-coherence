"""Entry point aplikasi desktop lokal Filterisasi Citra Digital Multi-Metrik."""

from __future__ import annotations

import multiprocessing
import sys
from pathlib import Path

from app.gui.main_window import launch_desktop_app


def get_app_base_dir() -> Path:
    """Gunakan folder tempat file .exe berada saat dibundel PyInstaller agar riwayat tetap tersimpan."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def main() -> None:
    multiprocessing.freeze_support()
    cache_root = get_app_base_dir() / ".work_cache"
    launch_desktop_app(cache_root=cache_root)


if __name__ == "__main__":
    main()
