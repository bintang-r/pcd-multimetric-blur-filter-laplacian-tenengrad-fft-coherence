"""Entry point aplikasi desktop lokal Filterisasi Citra Digital Multi-Metrik."""

from __future__ import annotations

from pathlib import Path

from app.gui.main_window import launch_desktop_app

BASE_DIR = Path(__file__).resolve().parent
CACHE_ROOT = BASE_DIR / ".work_cache"


def main() -> None:
    launch_desktop_app(cache_root=CACHE_ROOT)


if __name__ == "__main__":
    main()
