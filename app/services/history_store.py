"""Penyimpanan riwayat pengolahan persisten (SQLite + JSON + grafik PNG per sesi)."""

from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from app.config import RunSettings
from app.core.archive import ResolvedDataset
from app.core.metrics import ImageAudit


class HistoryStore:
    """Menyimpan dan memuat ulang riwayat analisis & ekspor antar sesi aplikasi."""

    def __init__(self, history_root: Path) -> None:
        self.root = history_root
        self.runs_dir = self.root / "runs"
        self.db_path = self.root / "history.db"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    dataset_name TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    input_type TEXT NOT NULL,
                    preset TEXT NOT NULL,
                    total_sebelum INTEGER NOT NULL,
                    total_terambil INTEGER NOT NULL,
                    lolos_tajam INTEGER NOT NULL,
                    lolos_soft INTEGER NOT NULL,
                    total_ditolak INTEGER NOT NULL,
                    persen_terambil REAL NOT NULL,
                    elapsed_sec REAL NOT NULL,
                    exported INTEGER NOT NULL DEFAULT 0,
                    export_outputs_json TEXT
                )
                """
            )
            conn.commit()

    def run_dir(self, run_id: str) -> Path:
        d = self.runs_dir / run_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def run_charts_dir(self, run_id: str) -> Path:
        d = self.run_dir(run_id) / "charts"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save_run(
        self,
        run_id: str,
        dataset: ResolvedDataset,
        records: List[ImageAudit],
        results: Dict[str, Any],
        settings: RunSettings,
        cfg: Dict[str, Any],
        chart_paths: Dict[str, Path],
        elapsed_sec: float,
    ) -> None:
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rdir = self.run_dir(run_id)
        cdir = self.run_charts_dir(run_id)

        persisted_charts: Dict[str, str] = {}
        for key, src_p in chart_paths.items():
            if src_p.exists():
                dst_p = cdir / src_p.name
                if src_p.resolve() != dst_p.resolve():
                    shutil.copy2(src_p, dst_p)
                persisted_charts[key] = str(dst_p)

        # Pastikan path grafik di payload menunjuk ke file persisten
        stored_results = dict(results)
        stored_results["created_at"] = created_at
        stored_results["charts"] = [
            {
                "key": ch["key"],
                "title": ch["title"],
                "path": persisted_charts.get(ch["key"], ch["path"]),
            }
            for ch in results.get("charts", [])
        ]

        payload = {
            "run_id": run_id,
            "created_at": created_at,
            "elapsed_sec": elapsed_sec,
            "dataset": {
                "source_path": str(dataset.source_path),
                "input_path": str(dataset.input_path),
                "base_out": str(dataset.base_out),
                "output_path": str(dataset.output_path),
                "before_path": str(dataset.before_path),
                "reject_path": str(dataset.reject_path),
                "report_path": str(dataset.report_path),
                "dataset_name": dataset.dataset_name,
                "is_archive_input": dataset.is_archive_input,
                "group_counts": dataset.group_counts,
            },
            "settings": asdict(settings),
            "cfg": cfg,
            "chart_paths": persisted_charts,
            "results": stored_results,
            "records": [asdict(r) for r in records],
        }
        (rdir / "payload.json").write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )

        kpi = results["kpi"]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO runs (
                    run_id, created_at, dataset_name, source_path, input_type, preset,
                    total_sebelum, total_terambil, lolos_tajam, lolos_soft, total_ditolak,
                    persen_terambil, elapsed_sec, exported, export_outputs_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    created_at,
                    dataset.dataset_name,
                    str(dataset.source_path),
                    "zip" if dataset.is_archive_input else "folder",
                    settings.preset,
                    int(kpi["total_sebelum"]),
                    int(kpi["total_terambil"]),
                    int(kpi["lolos_tajam"]),
                    int(kpi["lolos_soft"]),
                    int(kpi["total_ditolak"]),
                    float(kpi["persen_terambil"]),
                    float(elapsed_sec),
                    0,
                    None,
                ),
            )
            conn.commit()

    def update_export(self, run_id: str, export_outputs: Dict[str, Optional[str]]) -> None:
        exp_json = json.dumps(export_outputs, ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET exported = 1, export_outputs_json = ? WHERE run_id = ?",
                (exp_json, run_id),
            )
            conn.commit()

        payload_path = self.runs_dir / run_id / "payload.json"
        if payload_path.exists():
            try:
                data = json.loads(payload_path.read_text(encoding="utf-8"))
                data.setdefault("results", {})["export_outputs"] = export_outputs
                payload_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass

    def list_runs(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()

        result: List[Dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            raw_exp = item.pop("export_outputs_json", None)
            item["export_outputs"] = json.loads(raw_exp) if raw_exp else None
            item["exported"] = bool(item["exported"])
            result.append(item)
        return result

    def load_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        payload_path = self.runs_dir / run_id / "payload.json"
        if not payload_path.exists():
            return None
        return json.loads(payload_path.read_text(encoding="utf-8"))

    def delete_run(self, run_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))
            conn.commit()
            deleted = cur.rowcount > 0
        rdir = self.runs_dir / run_id
        if rdir.exists():
            shutil.rmtree(rdir, ignore_errors=True)
        return deleted

    def clear_all(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM runs")
            conn.commit()
        if self.runs_dir.exists():
            shutil.rmtree(self.runs_dir, ignore_errors=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
