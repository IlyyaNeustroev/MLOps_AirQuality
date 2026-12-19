"""Шаг 4. Загрузка Parquet из MinIO в ClickHouse (функция s3 читает файлы прямо из хранилища)."""
import argparse
import time
from pathlib import Path

import clickhouse_connect

from . import config
from .malls import MALLS, TYPE_NAMES

FEATURE_COLS = (["mall_id", "city", "ts_hour", "energy_kwh_adj", "n_readings", "avg_iaq"]
                + [f"e_{t}" for t in TYPE_NAMES]
                + ["temp_c", "humidity", "precip_mm", "wind_ms", "cloud_pct", "local_hour", "dow", "month",
                   "is_weekend", "is_holiday", "lag_168", "area_factor"])


def get_client():
    for attempt in range(30):
        try:
            return clickhouse_connect.get_client(host=config.CH_HOST, port=config.CH_PORT,
                                                 username=config.CH_USER, password=config.CH_PASSWORD)
        except Exception as exc:
            print(f"ClickHouse ещё не готов ({exc}); повтор {attempt + 1}/30")
            time.sleep(3)
    raise SystemExit("ClickHouse недоступен")


def s3_func(bucket: str, path: str) -> str:
    url = f"{config.MINIO_ENDPOINT}/{bucket}/{path}"
    return f"s3('{url}', '{config.MINIO_USER}', '{config.MINIO_PASSWORD}', 'Parquet')"


def create_schema(client):
    schema = (Path(__file__).resolve().parent.parent / "sql" / "01_schema.sql").read_text(encoding="utf-8")
    for statement in schema.split(";"):
        if statement.strip():
            client.command(statement)


def load_forecast(client):
    client.command("TRUNCATE TABLE energy.forecast")
    client.command(
        "INSERT INTO energy.forecast SELECT CAST(mall_id AS String), CAST(ts_hour AS DateTime), CAST(model AS String), "
        "CAST(actual_kwh AS Float64), CAST(pred_kwh AS Float64) FROM "
        + s3_func(config.BUCKET_CURATED, "forecast/*.parquet"))
    print(f"energy.forecast: {client.command('SELECT count() FROM energy.forecast')} строк")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--forecast-only", action="store_true", help="загрузить только таблицу прогноза")
    a = p.parse_args()

    client = get_client()
    create_schema(client)

    if a.forecast_only:
        load_forecast(client)
        return

    for table in ("sensor_readings", "mall_hourly", "features_hourly"):
        client.command(f"TRUNCATE TABLE energy.{table}")

    t0 = time.time()
    for mall in MALLS:
        src = s3_func(config.BUCKET_CURATED, f"sensor_readings/mall_p={mall['mall_id']}/*/*.parquet")
        try:
            client.command(f"""
                INSERT INTO energy.sensor_readings
                SELECT CAST(ts AS DateTime), CAST(mall_id AS String), CAST(sensor_id AS UInt16),
                       CAST(zone AS String), CAST(sensor_type AS String),
                       CAST(power_kw AS Float32), CAST(energy_kwh AS Float32), CAST(iaq_class AS Nullable(UInt8))
                FROM {src}""")
        except Exception as exc:
            print(f"{mall['mall_id']}: пропущен ({str(exc)[:200]})")
            continue
        n = client.command(f"SELECT count() FROM energy.sensor_readings WHERE mall_id = '{mall['mall_id']}'")
        print(f"{mall['mall_id']} {mall['city']}: строк в ClickHouse {n}, прошло {time.time() - t0:.0f} с")

    cols = ", ".join(FEATURE_COLS)
    client.command(f"INSERT INTO energy.features_hourly ({cols}) SELECT {cols} FROM "
                   + s3_func(config.BUCKET_CURATED, "features_hourly/*.parquet"))

    for table in ("sensor_readings", "mall_hourly", "features_hourly"):
        print(f"energy.{table}: {client.command(f'SELECT count() FROM energy.{table}')} строк")


if __name__ == "__main__":
    main()
