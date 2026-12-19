"""Запуск всех шагов подряд с журналом времени (reports/pipeline_log.jsonl)."""
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import config

STEPS = [
    ("weather", ["-m", "energy.weather"]),
    ("generator", ["-m", "energy.generator"]),
    ("etl", ["-m", "energy.etl"]),
    ("load_clickhouse", ["-m", "energy.load_clickhouse"]),
    ("train", ["-m", "energy.train"]),
    ("load_forecast", ["-m", "energy.load_clickhouse", "--forecast-only"]),
    ("storage_report", ["-m", "energy.storage_report"]),
    ("charts", ["-m", "energy.charts"]),
]


def main():
    extra = sys.argv[1:]  # например: --start 2025-01-01 --end 2025-01-14 (передаётся weather и generator)
    Path(config.REPORTS_DIR).mkdir(parents=True, exist_ok=True)
    log = Path(config.REPORTS_DIR) / "pipeline_log.jsonl"
    for name, args in STEPS:
        cmd = [sys.executable, *args] + (extra if name in ("weather", "generator") else [])
        print(f"\n=== {name}: {' '.join(cmd)}")
        t0 = time.time()
        code = subprocess.call(cmd)
        entry = {"step": name, "status": "ok" if code == 0 else "failed", "seconds": round(time.time() - t0, 1),
                 "at": datetime.now().isoformat(timespec="seconds")}
        with log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if code != 0:
            raise SystemExit(f"Шаг {name} завершился с ошибкой")
    print("\nПайплайн завершён. Журнал:", log)


if __name__ == "__main__":
    main()
