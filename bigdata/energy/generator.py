"""Шаг 2. Имитация сбора данных с 10 торговых центров (1000 датчиков)."""
import argparse
import gzip
import io
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from . import config, store
from .malls import HOLIDAYS_MMDD, MALLS, SENSOR_PLAN, TYPE_NAMES


def build_sensors():
    """Список датчиков центра: (тип, зона, номинальная мощность)."""
    sensors = []
    for type_name, count, nominal, zones in SENSOR_PLAN:
        for i in range(count):
            sensors.append((type_name, zones[i % len(zones)], nominal))
    return sensors


SENSORS = build_sensors()
TYPE_IDX = np.array([TYPE_NAMES.index(s[0]) for s in SENSORS])
NOMINAL = np.array([s[2] for s in SENSORS])


def simulate_day(mall: dict, mall_idx: int, day: pd.Timestamp, wx: pd.DataFrame) -> bytes:
    rng = np.random.default_rng([config.SEED, mall_idx, day.toordinal()])
    dev = np.random.default_rng([config.SEED, mall_idx, 0]).uniform(0.8, 1.2, len(SENSORS))

    n = 24 * 60 // config.INTERVAL_MIN
    ts = pd.date_range(day, periods=n, freq=f"{config.INTERVAL_MIN}min")
    hour_idx = (np.arange(n) * config.INTERVAL_MIN) // 60

    day_wx = wx.loc[day:day + pd.Timedelta(hours=23)]
    if len(day_wx) != 24:
        raise ValueError(f"Нет погоды на {day.date()} для {mall['mall_id']}")
    temp = day_wx["temp_c"].values[hour_idx]
    cloud = day_wx["cloud_pct"].values[hour_idx]

    local = ts + pd.Timedelta(hours=mall["utc_offset"])
    lh = local.hour.values + local.minute.values / 60.0
    weekend = local.dayofweek.values >= 5
    holiday = np.isin(local.strftime("%m-%d"), HOLIDAYS_MMDD)

    opened = ((lh >= 10) & (lh < 22)).astype(float)
    peak = np.exp(-((lh - 17.0) / 3.5) ** 2)
    occ = opened * (0.35 + 0.65 * peak) * np.where(weekend | holiday, 1.25, 1.0)
    demand = np.clip(np.maximum(0, 18 - temp) / 35.0 + np.maximum(0, temp - 24) / 12.0, 0, 1.3)

    curves = np.vstack([
        0.25 + 0.75 * occ,                                           # ventilation
        (0.10 + 0.90 * opened) * (0.9 + 0.2 * cloud / 100.0),        # lighting
        (0.15 + 0.85 * demand) * (0.55 + 0.45 * opened),             # hvac
        (0.75 + 0.012 * np.maximum(0, temp - 5)) * (0.92 + 0.08 * opened),  # refrigeration
        0.05 + 0.95 * occ,                                           # elevator
        0.30 + 0.70 * opened,                                        # other
    ])
    power = (NOMINAL * dev * mall["area_factor"])[:, None] * curves[TYPE_IDX] * rng.lognormal(0, 0.05, (len(SENSORS), n))

    iaq = np.full(power.shape, np.nan)
    vent = TYPE_IDX == 0
    iaq[vent] = np.clip(np.rint(occ * 2.2 + rng.normal(0, 0.6, (vent.sum(), n))), 0, 5)
    power[vent] *= 1 + 0.08 * iaq[vent]

    df = pd.DataFrame({
        "ts": np.tile(ts.strftime("%Y-%m-%d %H:%M:%S").values, len(SENSORS)),
        "mall_id": mall["mall_id"],
        "sensor_id": np.repeat(mall_idx * 100 + 1 + np.arange(len(SENSORS)), n),
        "zone": np.repeat([s[1] for s in SENSORS], n),
        "sensor_type": np.repeat([s[0] for s in SENSORS], n),
        "power_kw": power.ravel(),
        "iaq_class": iaq.ravel(),
    })

    # сбои датчиков: коды ошибок 9999 и -999
    bad = rng.random(len(df)) < 0.001
    df.loc[bad, "power_kw"] = rng.choice([9999.0, -999.0], bad.sum())
    df["energy_kwh"] = df["power_kw"] * config.INTERVAL_MIN / 60.0

    df = df.loc[rng.random(len(df)) >= 0.005]                       # потерянные пакеты
    dup = df.sample(frac=0.003, random_state=int(day.toordinal()))  # дубликаты
    df = pd.concat([df, dup], ignore_index=True)

    df["iaq_class"] = df["iaq_class"].astype("Int8")
    csv = df[["ts", "mall_id", "sensor_id", "zone", "sensor_type", "power_kw", "energy_kwh", "iaq_class"]] \
        .to_csv(index=False, float_format="%.3f")
    return gzip.compress(csv.encode(), compresslevel=5), len(df)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--start", default=config.START_DATE)
    p.add_argument("--end", default=config.END_DATE)
    p.add_argument("--malls", type=int, default=len(MALLS), help="сколько центров генерировать")
    p.add_argument("--workers", type=int, default=4)
    a = p.parse_args()

    store.ensure_buckets()
    weather = pd.read_csv(io.BytesIO(store.get_bytes(config.BUCKET_RAW, "weather/weather.csv")), parse_dates=["ts_hour"])
    wx_by_mall = {m: g.set_index("ts_hour").sort_index() for m, g in weather.groupby("mall_id")}

    days = pd.date_range(a.start, a.end, freq="D")
    tasks = [(m, i, d) for i, m in enumerate(MALLS[: a.malls]) for d in days]
    print(f"Центров: {a.malls}, дней: {len(days)}, файлов: {len(tasks)}, "
          f"строк в сутки на центр: {len(SENSORS) * 24 * 60 // config.INTERVAL_MIN}")

    t0, rows, size = time.time(), 0, 0

    def work(task):
        mall, idx, day = task
        data, n = simulate_day(mall, idx, day, wx_by_mall[mall["mall_id"]])
        store.put_bytes(config.BUCKET_RAW, f"sensors/mall_id={mall['mall_id']}/date={day.date()}.csv.gz", data)
        return n, len(data)

    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        for k, (n, s) in enumerate(pool.map(work, tasks), 1):
            rows += n
            size += s
            if k % 50 == 0 or k == len(tasks):
                print(f"  {k}/{len(tasks)} файлов, {rows:,} строк, {size / 1e6:.0f} МБ, {time.time() - t0:.0f} с")

    print(f"Готово: {len(tasks)} файлов, {rows:,} строк, {size / 1e6:.0f} МБ (gzip), {time.time() - t0:.0f} с")


if __name__ == "__main__":
    main()
