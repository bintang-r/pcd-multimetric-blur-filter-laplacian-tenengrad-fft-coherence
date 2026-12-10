"""Utilitas ekstraksi arsip aman (ZIP/RAR/7z) dengan progres & penemuan citra."""

from __future__ import annotations

import shutil
import subprocess
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from app.config import ARCHIVE_EXTS, IMAGE_EXTS

ProgressCallback = Callable[[str, int, int, str], None]


class JobCancelledError(Exception):
    """Dilempar saat pengguna menghentikan proses yang sedang berjalan."""


GENERATED_NAMES = {
    "hasil_seleksi",
    "sebelum_hasil",
    "ditolak",
    "laporan_seleksi",
}


@dataclass
class ResolvedDataset:
    source_path: Path
    input_path: Path
    base_out: Path
    output_path: Path
    before_path: Path
    reject_path: Path
    report_path: Path
    dataset_name: str
    is_archive_input: bool
    images: List[Tuple[Path, str]]
    group_counts: Dict[str, int]


def _check_cancel(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelledError("Proses dihentikan oleh pengguna.")


def _safe_target_path(dest_dir: Path, member_name: str) -> Path:
    dest_resolved = dest_dir.resolve()
    target = (dest_dir / member_name).resolve()
    try:
        target.relative_to(dest_resolved)
    except ValueError as exc:
        raise ValueError(f"Path tidak aman di dalam arsip: {member_name}") from exc
    return target


def safe_extract_archive(
    archive_path: Path,
    dest_dir: Path,
    on_progress: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Ekstrak arsip lokal langsung ke folder cache dengan pelaporan progres per file."""
    arc_size = archive_path.stat().st_size
    if arc_size == 0:
        raise ValueError(f"File arsip berukuran 0 byte (kosong/rusak): {archive_path}")

    dest_dir.mkdir(parents=True, exist_ok=True)
    ok = False

    if archive_path.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(archive_path, "r") as zf:
                members = [
                    m
                    for m in zf.infolist()
                    if not m.is_dir()
                    and "__MACOSX" not in Path(m.filename).parts
                    and not Path(m.filename).name.startswith(".")
                    and Path(m.filename).name.lower() != "thumbs.db"
                ]
                total = max(len(members), 1)
                if on_progress:
                    on_progress("extract", 0, total, f"Mengekstrak {archive_path.name} ({len(members):,} file)...")

                for idx, member in enumerate(members, 1):
                    _check_cancel(cancel_event)
                    target = _safe_target_path(dest_dir, member.filename)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member, "r") as src_f, open(target, "wb") as dst_f:
                        shutil.copyfileobj(src_f, dst_f, length=1024 * 1024)
                    if on_progress and (idx == total or idx % 25 == 0):
                        on_progress(
                            "extract",
                            idx,
                            total,
                            f"Mengekstrak {archive_path.name}: {idx:,}/{total:,} file",
                        )
            ok = True
        except JobCancelledError:
            shutil.rmtree(dest_dir, ignore_errors=True)
            raise
        except (NotImplementedError, zipfile.BadZipFile, RuntimeError):
            shutil.rmtree(dest_dir, ignore_errors=True)
            dest_dir.mkdir(parents=True, exist_ok=True)

    if not ok:
        _check_cancel(cancel_event)
        if on_progress:
            on_progress("extract", 0, 1, f"Mengekstrak {archive_path.name} via extractor eksternal...")

        seven_z = shutil.which("7z") or shutil.which("7za")
        if seven_z:
            res = subprocess.run(
                [seven_z, "x", "-y", f"-o{dest_dir}", str(archive_path)],
                capture_output=True,
                text=True,
            )
            ok = res.returncode == 0
            if not ok:
                raise RuntimeError(f"Gagal ekstrak {archive_path.name} (7z): {res.stderr[-400:]}")
        elif archive_path.suffix.lower() == ".zip" and shutil.which("tar"):
            res = subprocess.run(
                ["tar", "-xf", str(archive_path), "-C", str(dest_dir)],
                capture_output=True,
                text=True,
            )
            ok = res.returncode == 0
            if not ok:
                raise RuntimeError(f"Gagal ekstrak {archive_path.name} (tar): {res.stderr[-400:]}")
        else:
            raise RuntimeError(
                f"Format arsip {archive_path.suffix} membutuhkan 7-Zip (7z) di PATH, atau konversi ke .zip standar."
            )

        if on_progress:
            on_progress("extract", 1, 1, f"Ekstrak {archive_path.name} selesai.")

    shutil.rmtree(dest_dir / "__MACOSX", ignore_errors=True)


def discover_images(
    root: Path,
    ignore_dirs: Optional[set[Path]] = None,
) -> List[Tuple[Path, str]]:
    """Pindai semua citra valid sambil mempertahankan struktur folder/kelas asli."""
    ignore_resolved = {p.resolve() for p in (ignore_dirs or set())}
    found: List[Tuple[Path, str]] = []

    for p in sorted(root.rglob("*")):
        if (
            not p.is_file()
            or p.suffix.lower() not in IMAGE_EXTS
            or "__MACOSX" in p.parts
            or p.name.startswith(".")
        ):
            continue
        p_res = p.resolve()
        if any(ign in p_res.parents for ign in ignore_resolved):
            continue
        rel_parent = p.parent.relative_to(root)
        group_name = "(root)" if str(rel_parent) == "." else rel_parent.as_posix()
        found.append((p, group_name))

    return found


def resolve_input_source(
    input_source: str,
    output_base_dir: str,
    cache_root: Path,
    reextract_zip: bool = False,
    on_progress: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> ResolvedDataset:
    """Validasi input (file ZIP/arsip atau folder), ekstrak bila perlu, dan kumpulkan daftar citra."""
    raw = input_source.strip().strip('"').strip("'")
    if not raw:
        raise ValueError("Path file ZIP atau folder dataset belum diisi.")

    source_path = Path(raw).expanduser().resolve()
    if not source_path.exists():
        raise FileNotFoundError(f"Lokasi input tidak ditemukan: {source_path}")

    suggested_out_base: Optional[Path] = None
    multi_zip_mode = False
    zips_inside: List[Path] = []

    if source_path.is_dir():
        direct_imgs = [
            p
            for p in source_path.rglob("*")
            if p.is_file()
            and p.suffix.lower() in IMAGE_EXTS
            and not any(part in GENERATED_NAMES for part in p.parts)
            and "_hasil_seleksi" not in str(p)
            and "_ditolak_blur" not in str(p)
            and "_laporan_seleksi" not in str(p)
        ]
        if not direct_imgs:
            zips_inside = sorted(
                p
                for p in source_path.iterdir()
                if p.is_file()
                and p.suffix.lower() in ARCHIVE_EXTS
                and p.stem.lower() not in GENERATED_NAMES
                and not p.stem.endswith(("_hasil_seleksi", "_ditolak_blur", "_laporan_seleksi"))
                and p.stat().st_size > 0
            )
            if len(zips_inside) == 1:
                suggested_out_base = source_path
                source_path = zips_inside[0]
            elif len(zips_inside) > 1:
                suggested_out_base = source_path
                multi_zip_mode = True

    is_archive = multi_zip_mode or (
        source_path.is_file() and source_path.suffix.lower() in ARCHIVE_EXTS
    )
    dataset_name = (
        source_path.stem
        if (source_path.is_file() and source_path.suffix.lower() in ARCHIVE_EXTS)
        else source_path.name
    )

    extracted_base = cache_root / "_extracted_input"
    if multi_zip_mode:
        extract_root = extracted_base / dataset_name
        done_marker = extract_root / ".extract_done"
        if extract_root.exists() and (reextract_zip or not done_marker.exists()):
            shutil.rmtree(extract_root, ignore_errors=True)
        if not done_marker.exists():
            for zp in zips_inside:
                safe_extract_archive(zp, extract_root / zp.stem, on_progress=on_progress, cancel_event=cancel_event)
            done_marker.write_text("ok", encoding="utf-8")
        elif on_progress:
            on_progress("extract", 1, 1, f"Menggunakan cache ekstrak: {extract_root.name}")
        input_path = extract_root
    elif is_archive:
        extract_root = extracted_base / dataset_name
        done_marker = extract_root / ".extract_done"
        if extract_root.exists() and (reextract_zip or not done_marker.exists()):
            shutil.rmtree(extract_root, ignore_errors=True)
        if not done_marker.exists():
            safe_extract_archive(source_path, extract_root, on_progress=on_progress, cancel_event=cancel_event)
            done_marker.write_text("ok", encoding="utf-8")
        elif on_progress:
            on_progress("extract", 1, 1, f"Menggunakan cache ekstrak: {extract_root.name}")

        entries = [
            p for p in extract_root.iterdir()
            if p.name != "__MACOSX" and not p.name.startswith(".")
        ]
        input_path = entries[0] if (len(entries) == 1 and entries[0].is_dir()) else extract_root
    elif source_path.is_dir():
        input_path = source_path
    else:
        raise ValueError(f"Input harus berupa folder gambar atau file arsip (.zip/.rar/.7z): {source_path.name}")

    base_out = (
        Path(output_base_dir.strip().strip('"').strip("'")).expanduser().resolve()
        if output_base_dir.strip()
        else (suggested_out_base or source_path.parent)
    )
    output_path = base_out / "hasil_seleksi"
    before_path = base_out / "sebelum_hasil"
    reject_path = base_out / "ditolak"
    report_path = base_out / "laporan_seleksi"

    _check_cancel(cancel_event)
    if on_progress:
        on_progress("discover", 0, 1, f"Memindai struktur folder citra di {input_path.name}...")

    images = discover_images(input_path, ignore_dirs={output_path, before_path, reject_path, report_path})
    if not images:
        raise RuntimeError(f"Tidak ada file gambar ditemukan di lokasi: {input_path}")

    group_counts: Dict[str, int] = {}
    for _, grp in images:
        group_counts[grp] = group_counts.get(grp, 0) + 1

    if on_progress:
        on_progress(
            "discover",
            1,
            1,
            f"Ditemukan {len(images):,} citra pada {len(group_counts)} folder/kelas.",
        )

    return ResolvedDataset(
        source_path=source_path,
        input_path=input_path,
        base_out=base_out,
        output_path=output_path,
        before_path=before_path,
        reject_path=reject_path,
        report_path=report_path,
        dataset_name=dataset_name,
        is_archive_input=is_archive,
        images=images,
        group_counts=group_counts,
    )
