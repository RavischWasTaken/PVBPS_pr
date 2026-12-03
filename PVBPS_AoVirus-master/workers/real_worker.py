"""Worker, který drží samostatný proces skeneru a překládá jeho postup do herní smyčky.

PROČ WORKER NESKENUJE SÁM
    ``BaseWorker`` běží jako daemon vlákno uvnitř hry, takže by umřel spolu s ní.
    Skener má přežít zavření hry, a proto běží jako samostatný proces (``python -m scanner``).
    Tento worker ho jen spouští, hlídá a čte mu výstupní soubor.

CO WORKER DĚLÁ V ``step()``
    - nic neblokuje: přečte jen nové řádky z ``data/scanner/progress.dat`` a z fronty
      hotových nalezení; když nic nové není, vrátí ``None``.
    - nová nalezení sdruží za celou periodu do jednoho ``WorkerResult``, aby se
      fronta nezaplnila tisíci drobných zpráv.
    - ohlásí i fázi, souhrn a chybu, aby HUD (``worker: běží / nečinný``) věděl, co se děje.

CO WORKER DĚLÁ MIMO SMYČKU
    - ``on_start`` odmítne druhé spuštění, když už skener běží (kontrola přes PID
      v ``data/scanner/run.lock``), proto se dvě iterace nikdy nepřekrývají.
    - ``on_stop`` nechá skener dokončit nebo ho slušně vypne.

SOUBORY, KTERÉ ČTE
    ``data/scanner/progress.dat`` — jeden JSON objekt, atomicky přepisovaný;
    čte se při každé změně ``mtime``, ne řádek po řádku.
    ``data/scanner/findings.dat`` — JSONL, hotová nalezení; čtou se jen nové
    řádky od posledního uloženého offsetu.
    Pozice čtení se pamatuje v ``data/real_worker_offsets.json``, aby druhé
    spuštění hry nenačetlo stejná nalezení znovu od začátku.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import queue
import subprocess
import sys
from typing import Any

import config
from ml.predictor import Predictor
from scanner.state import LOCK_NAME, _pid_alive
from workers.base_worker import BaseWorker, WorkerResult

logger = logging.getLogger("toboggan.workers.real")

# Název workeru v registru i v HUD.
WORKER_NAME = "real"

# Kam worker ukládá, odkud naposledy přečetl ``findings.dat`` (JSONL soubor
# se jen dopisuje, takže stačí pamatovat si offset v bajtech).
OFFSETS_FILE_NAME = "real_worker_offsets.json"


class RealWorker(BaseWorker):
    """Spustí ``python -m scanner`` jako samostatný proces a čte jeho výstup.

    Worker sám nic neskenuje — jen jednou spustí skener na pozadí (přežije
    zavření hry) a v každé iteraci neblokujícím způsobem přečte, co skener
    mezitím zapsal do ``progress.dat`` a ``findings.dat``.
    """

    def __init__(
        self,
        result_queue: "queue.Queue[WorkerResult]",
        output_dir: Path | None = None,
        interval_sec: float = config.WORKER_POLL_INTERVAL_SEC,
        predictor: Predictor | None = None,
    ) -> None:
        super().__init__(
            name=WORKER_NAME,
            result_queue=result_queue,
            output_dir=output_dir,
            interval_sec=interval_sec,
        )
        # Predictor se nepoužívá přímo (skener má svůj vlastní), drží se jen
        # kvůli jednotnému konstruktoru s ostatními workery a pro testy.
        self._predictor = predictor or Predictor()
        self._offsets_path = config.DATA_DIR / OFFSETS_FILE_NAME
        self._findings_path = config.SCANNER_STATE_DIR / "findings.dat"
        self._progress_path = config.SCANNER_STATE_DIR / "progress.dat"
        self._lock_path = config.SCANNER_STATE_DIR / LOCK_NAME
        self._findings_offset = 0
        self._progress_mtime: float | None = None
        self._spawned = False

    # ------------------------------------------------------------------
    # Životní cyklus
    # ------------------------------------------------------------------
    def on_start(self) -> None:
        """Spustí skener na pozadí, pokud ještě neběží jiná instance."""
        self._load_offsets()
        if self._scanner_already_running():
            logger.info(
                "Worker '%s': skener už běží (PID v %s), nové spouštění přeskakuji.",
                self.name, self._lock_path,
            )
            return
        self._spawn_scanner()

    def on_stop(self) -> None:
        """Nic neukončuje — skener má podle návrhu přežít zavření hry."""
        if self._spawned:
            logger.info(
                "Worker '%s' končí, skener na pozadí běží dál (vlastní proces).",
                self.name,
            )

    def step(self) -> WorkerResult | None:
        """Přečte nové nalezení i stav postupu, bez blokování hlavního vlákna."""
        progress = self._read_progress()
        findings = self._read_new_findings()
        self._save_offsets()

        if progress is None and not findings:
            return None

        payload: dict[str, Any] = {"mode": "real"}
        if progress is not None:
            payload["progress"] = progress
        if findings:
            payload["findings"] = findings

        score = None
        if findings:
            scores = [float(item["score"]) for item in findings if isinstance(item.get("score"), (int, float))]
            if scores:
                score = max(scores)

        return WorkerResult(
            worker_name=self.name,
            timestamp=datetime.now(timezone.utc).isoformat(),
            payload=payload,
            score=score,
        )

    # ------------------------------------------------------------------
    # Spouštění skeneru
    # ------------------------------------------------------------------
    def _scanner_already_running(self) -> bool:
        """``True``, pokud ``run.lock`` ukazuje na stále živý proces."""
        try:
            info = json.loads(self._lock_path.read_text(encoding="utf-8"))
            pid = int(info.get("pid", 0))
        except (OSError, ValueError, TypeError):
            return False
        return _pid_alive(pid)

    def _spawn_scanner(self) -> None:
        """Spustí ``python -m scanner`` jako odpojený proces na pozadí."""
        popen_kwargs: dict[str, Any] = dict(
            cwd=str(config.PROJECT_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if sys.platform == "win32":
            # Nová skupina procesů: skener nedostane Ctrl+C/zavření konzole od hry.
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            # Nová session: skener přežije ukončení hry i jejího terminálu.
            popen_kwargs["start_new_session"] = True
        try:
            subprocess.Popen([sys.executable, "-m", "scanner"], **popen_kwargs)
            self._spawned = True
            logger.info("Worker '%s' spustil skener na pozadí.", self.name)
        except OSError as exc:
            logger.warning("Worker '%s' nemohl spustit skener: %s", self.name, exc)

    # ------------------------------------------------------------------
    # Čtení výstupů skeneru
    # ------------------------------------------------------------------
    def _read_progress(self) -> dict[str, Any] | None:
        """Vrátí obsah ``progress.dat``, jen pokud se od minula změnil."""
        try:
            mtime = self._progress_path.stat().st_mtime
        except OSError:
            return None
        if mtime == self._progress_mtime:
            return None
        try:
            data = json.loads(self._progress_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        self._progress_mtime = mtime
        return data if isinstance(data, dict) else None

    def _read_new_findings(self) -> list[dict[str, Any]]:
        """Přečte jen řádky ``findings.dat`` nové od posledního uloženého offsetu."""
        try:
            size = self._findings_path.stat().st_size
        except OSError:
            return []
        if size < self._findings_offset:
            # Soubor je kratší než naposledy (nový běh skeneru): čti znovu od začátku.
            self._findings_offset = 0

        results: list[dict[str, Any]] = []
        try:
            with self._findings_path.open("r", encoding="utf-8") as handle:
                handle.seek(self._findings_offset)
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue  # nedopsaný poslední řádek, příště se přečte celý
                    if isinstance(item, dict):
                        results.append(item)
                self._findings_offset = handle.tell()
        except OSError:
            return []
        return results

    # ------------------------------------------------------------------
    # Trvalá pozice čtení mezi spuštěními hry
    # ------------------------------------------------------------------
    def _load_offsets(self) -> None:
        try:
            data = json.loads(self._offsets_path.read_text(encoding="utf-8"))
            self._findings_offset = int(data.get("findings_offset", 0))
        except (OSError, ValueError, TypeError):
            self._findings_offset = 0

    def _save_offsets(self) -> None:
        try:
            self._offsets_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._offsets_path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps({"findings_offset": self._findings_offset}),
                encoding="utf-8",
            )
            os.replace(tmp, self._offsets_path)
        except OSError as exc:
            logger.debug("Worker '%s': offsety se nepodařilo uložit: %s", self.name, exc)
