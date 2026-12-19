"""Шаг 1. Погода (Open-Meteo, без ключа) и справочник центров -> хранилище raw/."""
import argparse
import io
import math

import numpy as np
import pandas as pd
import requests

from . import config, store
from .malls import MALLS

API = "https://archive-api.open-meteo.com/v1/archive"
VARS = "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,cloud_cover"


def fetch_city(mall: dict, start: str, end: str) -> pd.DataFrame:
    params = {"latitude": mall["lat"], "longitude": mall["lon"], "start_date": start, "end_date": end,
              "hourly": VARS, "timezone": "GMT", "wind_speed_unit": "ms"}
    resp = requests.get(API, params=params, timeout=60)
    resp.raise_for_status()
    h = resp.json()["hourly"]
    return pd.DataFrame({
        "mall_id": mall["mall_id"],
        "ts_hour": pd.to_datetime(h["time"]).strftime("%Y-%m-%d %H:00:00"),
        "temp_c": h["temperature_2m"], "humidity": h["relative_humidity_2m"],
        "precip_mm": h["precipitation"], "wind_ms": h["wind_speed_10m"], "cloud_pct": h["cloud_cover"],
        "source": "open-meteo",
    })


def synthetic_city(mall: dict, start: str, end: str) -> pd.DataFrame:
    """Запасной вариант без интернета: правдоподобный климат по широте и долготе."""
    rng = np.random.default_rng([config.SEED, int(mall["mall_id"][1:])])
    idx = pd.date_range(start, end + " 23:00", freq="h")
    doy = idx.dayofyear.values
    mean = 25.0 - 0.35 * mall["lat"]
    amp = 10.0 + (mall["lon"] - 30.0) * 0.12
    local_h = (idx.hour.values + mall["utc_offset"]) % 24
    temp = (mean - amp * np.cos(2 * math.pi * (doy - 15) / 365.0)
            - 3.0 * np.cos(2 * math.pi * (local_h - 3) / 24.0) + rng.normal(0, 2.0, len(idx)))
    hum = np.clip(75 - 0.9 * (temp - mean) + rng.normal(0, 8, len(idx)), 20, 100)
    return pd.DataFrame({
        "mall_id": mall["mall_id"], "ts_hour": idx.strftime("%Y-%m-%d %H:00:00"),
        "temp_c": temp.round(1), "humidity": hum.round(0),
        "precip_mm": np.clip(rng.normal(-0.2, 0.6, len(idx)), 0, None).round(1),
        "wind_ms": np.clip(rng.normal(3.5, 1.8, len(idx)), 0, None).round(1),
        "cloud_pct": np.clip(rng.normal(60, 35, len(idx)), 0, 100).round(0),
        "source": "synthetic",
    })


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--start", default=config.START_DATE)
    p.add_argument("--end", default=config.END_DATE)
    p.add_argument("--offline", action="store_true", help="не обращаться к Open-Meteo")
    a = p.parse_args()

    store.ensure_buckets()
    frames = []
    for mall in MALLS:
        try:
            if a.offline:
                raise RuntimeError("offline")
            df = fetch_city(mall, a.start, a.end)
            print(f"{mall['mall_id']} {mall['city']}: {len(df)} часов из Open-Meteo")
        except Exception as exc:
            print(f"{mall['mall_id']} {mall['city']}: Open-Meteo недоступен ({exc}); использую синтетическую погоду")
            df = synthetic_city(mall, a.start, a.end)
        frames.append(df)

    weather = pd.concat(frames, ignore_index=True)
    store.put_bytes(config.BUCKET_RAW, "weather/weather.csv", weather.to_csv(index=False).encode())
    store.put_bytes(config.BUCKET_RAW, "dimensions/malls.csv", pd.DataFrame(MALLS).to_csv(index=False).encode())
    print(f"Готово: weather.csv ({len(weather)} строк) и malls.csv записаны в {config.BUCKET_RAW}/")


if __name__ == "__main__":
    main()
