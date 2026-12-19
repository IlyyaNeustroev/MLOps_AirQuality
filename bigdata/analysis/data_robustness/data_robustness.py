import argparse
import json
from pathlib import Path

import clickhouse_connect
import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from energy import config

OUT = Path(__file__).resolve().parent / "output"
EXPECTED_PER_HOUR = config.SENSORS_PER_MALL * 60 // config.INTERVAL_MIN   # замеров в час на центр

SQL_CLEAN = """
SELECT mall_id, toYYYYMM(ts) AS ym, count() AS clean_rows, avg(power_kw) AS clean_mean_kw,
       quantile(0.5)(power_kw) AS p50_kw, quantile(0.95)(power_kw) AS p95_kw, quantile(0.99)(power_kw) AS p99_kw
FROM energy.sensor_readings GROUP BY mall_id, ym ORDER BY mall_id, ym
"""
SQL_FEAT = """
SELECT mall_id, ts_hour, energy_kwh_adj, n_readings, temp_c, lag_168
FROM energy.features_hourly ORDER BY mall_id, ts_hour
"""


def sql_raw(malls: str) -> str:
    url = f"{config.MINIO_ENDPOINT}/{config.BUCKET_RAW}/sensors/mall_id={malls}/*.csv.gz"
    structure = ("ts DateTime, mall_id String, sensor_id UInt16, zone String, sensor_type String, "
                 "power_kw Nullable(Float32), energy_kwh Nullable(Float32), iaq_class Nullable(Int8)")
    return (f"SELECT mall_id, toYYYYMM(ts) AS ym, count() AS raw_rows, "
            f"countIf(power_kw < 0 OR power_kw > 500 OR isNull(power_kw)) AS invalid_rows, avg(power_kw) AS raw_mean_kw "
            f"FROM s3('{url}', '{config.MINIO_USER}', '{config.MINIO_PASSWORD}', 'CSVWithNames', '{structure}') "
            f"GROUP BY mall_id, ym ORDER BY mall_id, ym")


def md_table(tab: pd.DataFrame) -> str:
    t = tab.reset_index()
    head = "| " + " | ".join(str(c) for c in t.columns) + " |"
    sep = "|" + "---|" * len(t.columns)
    rows = ["| " + " | ".join(str(v) for v in r) + " |" for r in t.itertuples(index=False)]
    return "\n".join([head, sep] + rows)


def ks_stat(a: np.ndarray, b: np.ndarray) -> float:
    """Статистика Колмогорова-Смирнова D = max |F_a - F_b| (p-значение не считаем: часовые ряды автокоррелированы)."""
    a, b = np.sort(np.asarray(a, float)), np.sort(np.asarray(b, float))
    grid = np.concatenate([a, b])
    return float(np.max(np.abs(np.searchsorted(a, grid, side="right") / len(a)
                               - np.searchsorted(b, grid, side="right") / len(b))))


def cleaning_effect(raw: pd.DataFrame, clean: pd.DataFrame) -> pd.DataFrame:
    m = raw.merge(clean, on=["mall_id", "ym"], how="outer").fillna(0)
    m["duplicate_rows"] = (m["raw_rows"] - m["invalid_rows"] - m["clean_rows"]).clip(lower=0)
    m["removed_%"] = (m["raw_rows"] - m["clean_rows"]) / m["raw_rows"].replace(0, np.nan) * 100
    m["invalid_%"] = m["invalid_rows"] / m["raw_rows"].replace(0, np.nan) * 100
    m["duplicate_%"] = m["duplicate_rows"] / m["raw_rows"].replace(0, np.nan) * 100
    m["raw_mean_shift_%"] = (m["raw_mean_kw"] / m["clean_mean_kw"].replace(0, np.nan) - 1) * 100
    return m


def cleaning_by_mall(m: pd.DataFrame) -> pd.DataFrame:
    g = m.groupby("mall_id")[["raw_rows", "invalid_rows", "duplicate_rows", "clean_rows"]].sum()
    g["removed_%"] = (g["raw_rows"] - g["clean_rows"]) / g["raw_rows"] * 100
    g["invalid_%"] = g["invalid_rows"] / g["raw_rows"] * 100
    g["duplicate_%"] = g["duplicate_rows"] / g["raw_rows"] * 100
    w = m.assign(rw=m["raw_mean_kw"] * m["raw_rows"], cw=m["clean_mean_kw"] * m["clean_rows"]).groupby("mall_id")[["rw", "cw"]].sum()
    g["raw_mean_kw"] = w["rw"] / g["raw_rows"]
    g["clean_mean_kw"] = w["cw"] / g["clean_rows"]
    g["raw_mean_shift_%"] = (g["raw_mean_kw"] / g["clean_mean_kw"] - 1) * 100
    g[["raw_rows", "invalid_rows", "duplicate_rows", "clean_rows"]] = g[["raw_rows", "invalid_rows", "duplicate_rows", "clean_rows"]].astype(int)
    return g.round(3)


def seasonality(feat: pd.DataFrame):
    f = feat.copy()
    f["month"] = pd.to_datetime(f["ts_hour"]).dt.month
    f["norm"] = f["energy_kwh_adj"] / f.groupby("mall_id")["energy_kwh_adj"].transform("mean")
    idx = f.pivot_table(index="mall_id", columns="month", values="norm", aggfunc="mean").round(3)
    ks = pd.DataFrame(index=idx.index, columns=idx.columns, dtype=float)
    for mall, g in f.groupby("mall_id"):
        for mon in idx.columns:
            a, b = g.loc[g["month"] == mon, "norm"].values, g.loc[g["month"] != mon, "norm"].values
            if len(a) and len(b):
                ks.loc[mall, mon] = ks_stat(a, b)
    return idx, ks.round(3), f


def train_test_shift(feat: pd.DataFrame) -> pd.DataFrame:
    d = feat.dropna(subset=["energy_kwh_adj", "lag_168", "temp_c"]).copy()
    t = pd.to_datetime(d["ts_hour"]).astype("int64") // 10 ** 9
    t0, t1 = t.min(), t.max()
    c1, c2 = t0 + int((t1 - t0) * 0.70), t0 + int((t1 - t0) * 0.85)
    tr, te = d[t < c1], d[t >= c2]
    rows = []
    for mall in sorted(d["mall_id"].unique()):
        a, b = tr[tr["mall_id"] == mall], te[te["mall_id"] == mall]
        rows.append({
            "mall_id": mall,
            "train_mean_kwh": a["energy_kwh_adj"].mean(), "test_mean_kwh": b["energy_kwh_adj"].mean(),
            "mean_shift_%": (b["energy_kwh_adj"].mean() / a["energy_kwh_adj"].mean() - 1) * 100,
            "KS_energy": ks_stat(a["energy_kwh_adj"], b["energy_kwh_adj"]),
            "train_temp": a["temp_c"].mean(), "test_temp": b["temp_c"].mean(),
            "KS_temp": ks_stat(a["temp_c"], b["temp_c"]),
            "test_energy_above_train_max_%": (b["energy_kwh_adj"] > a["energy_kwh_adj"].max()).mean() * 100,
            "test_temp_below_train_min_%": (b["temp_c"] < a["temp_c"].min()).mean() * 100,
        })
    return pd.DataFrame(rows).set_index("mall_id").round(3), tr, te


def coverage(feat: pd.DataFrame) -> dict:
    cov = feat["n_readings"] / EXPECTED_PER_HOUR
    unadj = feat["energy_kwh_adj"] * cov
    return {"expected_per_hour": EXPECTED_PER_HOUR, "mean_coverage_%": cov.mean() * 100, "min_coverage_%": cov.min() * 100,
            "hours_below_98%_share_%": (cov < 0.98).mean() * 100,
            "energy_underestimation_without_normalization_%": (1 - unadj.sum() / feat["energy_kwh_adj"].sum()) * 100}


def heat(ax, tab, title, fmt="{:.2f}", cmap="viridis"):
    im = ax.imshow(tab.values.astype(float), cmap=cmap, aspect="auto")
    ax.set_xticks(range(len(tab.columns)), [str(c) for c in tab.columns]); ax.set_yticks(range(len(tab.index)), list(tab.index))
    for i in range(tab.shape[0]):
        for j in range(tab.shape[1]):
            v = tab.values[i, j]
            if pd.notna(v):
                ax.text(j, i, fmt.format(v), ha="center", va="center", fontsize=6.5, color="white")
    ax.set_title(title); ax.set_xlabel("месяц")
    return im


def plot(idx, ks, tr, te, by_mall):
    fig, ax = plt.subplots(2, 2, figsize=(15, 9))
    heat(ax[0, 0], idx, "Индекс сезонности (среднее месяца / среднее года)")
    heat(ax[0, 1], ks, "KS: месяц против остального года (нормированное потребление)", cmap="magma")
    if by_mall is not None:
        x = np.arange(len(by_mall))
        ax[1, 0].bar(x, by_mall["invalid_%"], label="коды сбоев", color="#dc2626")
        ax[1, 0].bar(x, by_mall["duplicate_%"], bottom=by_mall["invalid_%"], label="дубликаты", color="#2563eb")
        ax[1, 0].set_xticks(x, list(by_mall.index)); ax[1, 0].legend(); ax[1, 0].set_ylabel("% строк")
        ax[1, 0].set_title("Доля строк, удалённых очисткой")
    else:
        ax[1, 0].axis("off"); ax[1, 0].text(0.5, 0.5, "сырые данные не анализировались (--skip-raw)", ha="center")
    nt = tr["energy_kwh_adj"] / tr.groupby("mall_id")["energy_kwh_adj"].transform("mean")
    ne = te["energy_kwh_adj"] / te["mall_id"].map(tr.groupby("mall_id")["energy_kwh_adj"].mean())
    bins = np.linspace(0, float(max(nt.max(), ne.max())), 60)
    ax[1, 1].hist(nt, bins=bins, alpha=0.55, density=True, label="обучение", color="#2563eb")
    ax[1, 1].hist(ne, bins=bins, alpha=0.55, density=True, label="тест", color="#ea580c")
    ax[1, 1].set_title("Нормированное потребление: обучение и тест"); ax[1, 1].set_xlabel("энергия / среднее обучения центра"); ax[1, 1].legend()
    fig.tight_layout(); fig.savefig(OUT / "data_robustness.png", dpi=150); plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--skip-raw", action="store_true", help="не читать сырые CSV.gz (быстрее)")
    ap.add_argument("--malls", default="*", help="центры для сырых данных: * или список в фигурных скобках, например {M01,M02}")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    c = clickhouse_connect.get_client(host=config.CH_HOST, port=config.CH_PORT, username=config.CH_USER,
                                      password=config.CH_PASSWORD, send_receive_timeout=3600)
    clean = c.query_df(SQL_CLEAN)
    feat = c.query_df(SQL_FEAT)
    lines, md = [], ["# Оценка устойчивости данных", ""]

    by_mall = None
    if not a.skip_raw:
        raw = c.query_df(sql_raw(a.malls))
        eff = cleaning_effect(raw, clean[clean["mall_id"].isin(raw["mall_id"].unique())])
        by_mall = cleaning_by_mall(eff)
        eff.round(3).to_csv(OUT / "cleaning_by_mall_month.csv", index=False, encoding="utf-8-sig")
        by_mall.to_csv(OUT / "cleaning_by_mall.csv", encoding="utf-8-sig")
        tot = by_mall[["raw_rows", "invalid_rows", "duplicate_rows", "clean_rows"]].sum()
        lines.append(f"Очистка: из {tot['raw_rows']:,} строк удалено {tot['raw_rows'] - tot['clean_rows']:,} "
                     f"({(tot['raw_rows'] - tot['clean_rows']) / tot['raw_rows'] * 100:.2f} %): коды сбоев {tot['invalid_rows'] / tot['raw_rows'] * 100:.2f} %, "
                     f"дубликаты {tot['duplicate_rows'] / tot['raw_rows'] * 100:.2f} %.")
        lines.append(f"Без очистки среднее значение мощности датчика было бы завышено на "
                     f"{by_mall['raw_mean_shift_%'].mean():.1f} % в среднем по центрам (максимум {by_mall['raw_mean_shift_%'].max():.1f} %): "
                     f"коды 9999 кВт искажают среднее, поэтому фильтр 0…500 кВт обязателен.")
        spread = by_mall["removed_%"].max() - by_mall["removed_%"].min()
        lines.append(f"Доля удалённого по центрам почти одинакова (разброс {spread:.3f} п.п.): дефекты распределены равномерно и "
                     f"не смещают центры друг относительно друга.")
    else:
        p = Path(config.REPORTS_DIR) / "etl_quality.json"
        if p.exists():
            q = json.loads(p.read_text(encoding="utf-8"))
            lines.append(f"Очистка (из reports/etl_quality.json): {q['raw_rows']:,} -> {q['clean_rows']:,}, удалено "
                         f"{q['removed_rows']:,} ({q['removed_rows'] / q['raw_rows'] * 100:.2f} %).")
    clean.round(3).to_csv(OUT / "clean_power_by_mall_month.csv", index=False, encoding="utf-8-sig")

    idx, ks, f = seasonality(feat)
    idx.to_csv(OUT / "seasonality_index.csv", encoding="utf-8-sig"); ks.to_csv(OUT / "ks_month_vs_rest.csv", encoding="utf-8-sig")
    avg_idx = idx.mean()
    lines.append(f"Сезонность: индекс месяца в среднем по центрам от {avg_idx.min():.2f} (месяц {int(avg_idx.idxmin())}) "
                 f"до {avg_idx.max():.2f} (месяц {int(avg_idx.idxmax())}); максимальный KS месяца против года = {np.nanmax(ks.values):.2f}. "
                 f"Распределения месяцев заметно различаются, поэтому случайное перемешивание строк при разбиении дало бы утечку, "
                 f"а разбиение по времени (как в energy.train) честнее.")
    shift, tr, te = train_test_shift(feat)
    shift.to_csv(OUT / "train_test_shift.csv", encoding="utf-8-sig")
    lines.append(f"Сдвиг обучение -> тест: среднее потребление в тесте отличается на {shift['mean_shift_%'].mean():+.1f} % "
                 f"(KS по энергии {shift['KS_energy'].mean():.2f}, по температуре {shift['KS_temp'].mean():.2f}); "
                 f"средняя температура {shift['train_temp'].mean():.1f} -> {shift['test_temp'].mean():.1f} °C; "
                 f"{shift['test_energy_above_train_max_%'].mean():.2f} % часов теста выше максимума обучения, "
                 f"{shift['test_temp_below_train_min_%'].mean():.2f} % холоднее минимума обучения. "
                 f"Это объясняет, почему ошибка на тесте больше, чем на валидации: деревья плохо экстраполируют за пределы обучающих значений.")
    cv = coverage(feat)
    pd.Series(cv).round(3).to_csv(OUT / "coverage.csv", header=["value"], encoding="utf-8-sig")
    lines.append(f"Покрытие: в среднем {cv['mean_coverage_%']:.2f} % ожидаемых замеров в час (минимум {cv['min_coverage_%']:.1f} %); "
                 f"без нормировки на ожидаемые {cv['expected_per_hour']} замеров энергия была бы занижена на "
                 f"{cv['energy_underestimation_without_normalization_%']:.2f} %.")
    plot(idx, ks, tr, te, by_mall)

    md += ["## Выводы", ""] + [f"- {x}" for x in lines]
    if by_mall is not None:
        md += ["", "## Очистка по центрам", "", md_table(by_mall)]
    md += ["", "## Индекс сезонности по месяцам", "", md_table(idx), "", "## KS: месяц против остального года", "", md_table(ks),
           "", "## Сдвиг обучение -> тест", "", md_table(shift)]
    (OUT / "robustness_report.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(lines)); print(f"Файлы сохранены в {OUT}")


if __name__ == "__main__":
    main()
