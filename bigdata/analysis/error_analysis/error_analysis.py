"""Анализ ошибок лучшей модели (GBT): где и когда прогноз ошибается сильнее всего.

Читает energy.forecast (прогноз на тестовом периоде) и energy.features_hourly (признаки) из ClickHouse,
считает MAE / RMSE / MAPE / смещение по центрам, часам суток, дням недели, типам дней и температурным
интервалам, сравнивает с бейзлайном (потребление неделей раньше) и сохраняет таблицы, график и сводку
в analysis/error_analysis/output/. Основной пайплайн не изменяется: скрипт только читает данные.

Запуск (из папки bigdata): docker compose exec app python -m analysis.error_analysis.error_analysis
"""
import argparse
from pathlib import Path

import clickhouse_connect
import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from energy import config

OUT = Path(__file__).resolve().parent / "output"
DOW = {1: "Вс", 2: "Пн", 3: "Вт", 4: "Ср", 5: "Чт", 6: "Пт", 7: "Сб"}   # Spark dayofweek: 1 = воскресенье
SQL = """
SELECT f.mall_id AS mall_id, f.ts_hour AS ts_hour, f.model AS model,
       f.actual_kwh AS actual, f.pred_kwh AS pred, h.lag_168 AS baseline,
       h.local_hour AS local_hour, h.dow AS dow, h.is_holiday AS is_holiday,
       h.is_weekend AS is_weekend, h.temp_c AS temp_c
FROM energy.forecast AS f
INNER JOIN energy.features_hourly AS h ON f.mall_id = h.mall_id AND f.ts_hour = h.ts_hour
"""
COLS = ["actual", "pred", "baseline"]


def md_table(tab: pd.DataFrame) -> str:
    """Markdown-таблица без зависимости от tabulate."""
    t = tab.reset_index()
    head = "| " + " | ".join(str(c) for c in t.columns) + " |"
    sep = "|" + "---|" * len(t.columns)
    rows = ["| " + " | ".join(str(v) for v in r) + " |" for r in t.itertuples(index=False)]
    return "\n".join([head, sep] + rows)


def load(client) -> pd.DataFrame:
    df = client.query_df(SQL)
    return df.dropna(subset=COLS + ["local_hour", "dow"]).reset_index(drop=True)


def metrics(g: pd.DataFrame) -> pd.Series:
    err = g["pred"] - g["actual"]
    ae = err.abs()
    mae_base = (g["baseline"] - g["actual"]).abs().mean()
    pos = g["actual"] > 0
    return pd.Series({
        "n": len(g),
        "MAE": ae.mean(),
        "RMSE": float(np.sqrt((err ** 2).mean())),
        "MAPE_%": float((ae[pos] / g.loc[pos, "actual"]).mean() * 100),
        "bias": err.mean(),
        "MAE_baseline": mae_base,
        "gain_vs_baseline_%": float((1 - ae.mean() / mae_base) * 100) if mae_base else np.nan,
    })


def by(df: pd.DataFrame, key) -> pd.DataFrame:
    out = df.groupby(key, observed=True)[COLS].apply(metrics)
    out["n"] = out["n"].astype(int)
    return out.round(3)


def analyze(df: pd.DataFrame) -> dict:
    df = df.copy()
    df["day_type"] = np.where(df["is_holiday"] == 1, "Праздник", np.where(df["is_weekend"] == 1, "Выходной", "Будний"))
    df["dow_name"] = df["dow"].map(DOW)
    df["date"] = pd.to_datetime(df["ts_hour"]).dt.date
    df["temp_bin"] = pd.cut(df["temp_c"], [-60, -15, -5, 5, 15, 25, 60],
                            labels=["< -15", "-15…-5", "-5…5", "5…15", "15…25", "> 25"])
    df["abs_err"] = (df["pred"] - df["actual"]).abs()
    tables = {
        "overall": metrics(df).to_frame("value").T.round(3),
        "by_mall": by(df, "mall_id"),
        "by_hour": by(df, "local_hour"),
        "by_dow": by(df, "dow_name").reindex(["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]),
        "by_day_type": by(df, "day_type"),
        "by_temp": by(df, "temp_bin"),
        "worst_days": df.groupby("date")[COLS].apply(metrics).round(3).sort_values("MAE", ascending=False).head(10),
        "worst_hours": df.sort_values("abs_err", ascending=False).head(10)[
            ["mall_id", "ts_hour", "local_hour", "dow_name", "actual", "pred", "abs_err"]].round(2),
    }
    return {"df": df, "tables": tables}


def findings(t: dict) -> list:
    o = t["overall"].iloc[0]
    m, h, d, dt = t["by_mall"], t["by_hour"], t["by_dow"], t["by_day_type"]
    lines = [f"Всего часов в тесте: {int(o['n'])}. MAE = {o['MAE']:.1f} кВт·ч, RMSE = {o['RMSE']:.1f} кВт·ч, "
             f"MAPE = {o['MAPE_%']:.2f} %, смещение = {o['bias']:+.1f} кВт·ч.",
             f"Относительно бейзлайна (потребление неделей раньше) MAE ниже на {o['gain_vs_baseline_%']:.1f} %.",
             f"Хуже всего по MAPE: центр {m['MAPE_%'].idxmax()} ({m['MAPE_%'].max():.2f} %), лучше всего: "
             f"{m['MAPE_%'].idxmin()} ({m['MAPE_%'].min():.2f} %). По абсолютной MAE хуже всего {m['MAE'].idxmax()} "
             f"({m['MAE'].max():.1f} кВт·ч).",
             f"Самый ошибочный час суток (местное время): {int(h['MAE'].idxmax())}:00, MAE {h['MAE'].max():.1f} кВт·ч; "
             f"самый точный: {int(h['MAE'].idxmin())}:00, MAE {h['MAE'].min():.1f}.",
             f"Самый ошибочный день недели: {d['MAE'].idxmax()} (MAE {d['MAE'].max():.1f}), самый точный: {d['MAE'].idxmin()}."]
    if "Праздник" in dt.index and "Будний" in dt.index:
        r = dt.loc["Праздник", "MAE"] / dt.loc["Будний", "MAE"]
        lines.append(f"Праздничные часы ({int(dt.loc['Праздник', 'n'])} шт. в тесте): MAE в {r:.2f} раза "
                     f"{'больше' if r > 1 else 'меньше'}, чем в будни.")
    else:
        lines.append("В тестовом периоде нет праздничных часов, поэтому влияние праздников на ошибку по этой выборке оценить нельзя.")
    lines.append(f"Среднее смещение {o['bias']:+.1f} кВт·ч: "
                 f"{'модель в среднем занижает потребление' if o['bias'] < 0 else 'модель в среднем завышает потребление'}.")
    return lines


def plot(res: dict):
    t, df = res["tables"], res["df"]
    fig, ax = plt.subplots(2, 3, figsize=(16, 8.5))
    h = t["by_hour"]
    ax[0, 0].bar(h.index, h["MAE"], color="#2563eb"); ax[0, 0].set_title("MAE по часам суток (местное время)")
    ax[0, 0].set_xlabel("час"); ax[0, 0].set_ylabel("кВт·ч")
    d = t["by_dow"]
    ax[0, 1].bar(d.index, d["MAE"], color="#0f766e"); ax[0, 1].set_title("MAE по дням недели")
    m = t["by_mall"]
    ax[0, 2].bar(m.index, m["MAPE_%"], color="#dc2626"); ax[0, 2].set_title("MAPE по центрам, %")
    dt = t["by_day_type"]
    ax[1, 0].bar(dt.index, dt["MAPE_%"], color="#7c3aed"); ax[1, 0].set_title("MAPE по типам дней, %")
    tb = t["by_temp"].dropna(subset=["MAE"])
    ax[1, 1].bar(tb.index.astype(str), tb["MAE"], color="#ea580c"); ax[1, 1].set_title("MAE по температуре, °C")
    s = df.sample(min(len(df), 4000), random_state=1)
    ax[1, 2].scatter(s["actual"], s["pred"], s=5, alpha=0.4, color="#1d4ed8")
    lim = [0, float(max(s["actual"].max(), s["pred"].max()))]
    ax[1, 2].plot(lim, lim, color="black", lw=1); ax[1, 2].set_title("Факт и прогноз (кВт·ч)")
    ax[1, 2].set_xlabel("факт"); ax[1, 2].set_ylabel("прогноз")
    fig.suptitle(f"Анализ ошибок модели {df['model'].iloc[0]} на тестовом периоде", fontsize=14)
    fig.tight_layout()
    fig.savefig(OUT / "error_analysis.png", dpi=150)
    plt.close(fig)


def main():
    argparse.ArgumentParser(description=__doc__.split("\n")[0]).parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    client = clickhouse_connect.get_client(host=config.CH_HOST, port=config.CH_PORT,
                                           username=config.CH_USER, password=config.CH_PASSWORD)
    df = load(client)
    if df.empty:
        raise SystemExit("energy.forecast пуста: сначала выполните train и load_clickhouse --forecast-only")
    res = analyze(df)
    for name, tab in res["tables"].items():
        tab.to_csv(OUT / f"{name}.csv", encoding="utf-8-sig")
    plot(res)
    lines = findings(res["tables"])
    md = ["# Анализ ошибок модели", "", "## Выводы", ""] + [f"- {x}" for x in lines]
    for title, key in (("По центрам", "by_mall"), ("По часам суток", "by_hour"), ("По дням недели", "by_dow"),
                       ("По типам дней", "by_day_type"), ("По температуре", "by_temp"), ("10 худших суток", "worst_days")):
        md += ["", f"## {title}", "", md_table(res["tables"][key])]
    (OUT / "summary.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(lines))
    print(f"Файлы сохранены в {OUT}")


if __name__ == "__main__":
    main()
