"""Отчёт о хранении: размеры данных в MinIO и ClickHouse (для раздела «Хранение данных»)."""
import json
from pathlib import Path

from . import config, store
from .load_clickhouse import get_client


def mb(x):
    return round(x / 1e6, 1)


def main():
    Path(config.REPORTS_DIR).mkdir(parents=True, exist_ok=True)
    report = {}
    for label, bucket, prefix in [("raw_csv_gz", config.BUCKET_RAW, "sensors/"),
                                  ("curated_parquet_zstd", config.BUCKET_CURATED, "sensor_readings/"),
                                  ("features_parquet", config.BUCKET_CURATED, "features_hourly/")]:
        n, size = store.list_size(bucket, prefix)
        report[label] = {"files": n, "size_mb": mb(size)}

    client = get_client()
    rows = client.query("""
        SELECT table, sum(rows) AS rows, sum(bytes_on_disk) AS disk, sum(data_uncompressed_bytes) AS raw,
               count() AS parts, uniqExact(partition) AS partitions
        FROM system.parts WHERE database = 'energy' AND active GROUP BY table ORDER BY table""").result_rows
    report["clickhouse"] = {r[0]: {"rows": r[1], "on_disk_mb": mb(r[2]), "uncompressed_mb": mb(r[3]),
                                   "ratio": round(r[3] / r[2], 2) if r[2] else None, "parts": r[4], "partitions": r[5]}
                            for r in rows}

    out = Path(config.REPORTS_DIR)
    (out / "storage_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["| Хранилище | Файлы/части | Размер, МБ |", "|---|---|---|"]
    for k in ("raw_csv_gz", "curated_parquet_zstd", "features_parquet"):
        lines.append(f"| MinIO: {k} | {report[k]['files']} | {report[k]['size_mb']} |")
    for t, v in report["clickhouse"].items():
        lines.append(f"| ClickHouse: {t} ({v['rows']} строк, сжатие x{v['ratio']}) | {v['parts']} | {v['on_disk_mb']} |")
    (out / "storage_report.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
