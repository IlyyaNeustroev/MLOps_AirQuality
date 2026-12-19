"""Шаг 6. Графики для отчёта и презентации -> reports/figures/*.png"""
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from . import config
from .load_clickhouse import get_client

OUT = Path(config.REPORTS_DIR) / "figures"


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(OUT / name, dpi=150)
    plt.close(fig)
    print("сохранено:", OUT / name)


def main():
    c = get_client()

    df = c.query_df("SELECT ts_hour, energy_kwh_adj, temp_c FROM energy.features_hourly "
                    "WHERE mall_id = 'M01' ORDER BY ts_hour LIMIT 168")
    fig, ax = plt.subplots(figsize=(11, 4))
    ax.plot(df["ts_hour"], df["energy_kwh_adj"], color="#1d4ed8")
    ax.set_ylabel("кВт·ч в час")
    ax2 = ax.twinx()
    ax2.plot(df["ts_hour"], df["temp_c"], color="#dc2626", alpha=0.7)
    ax2.set_ylabel("температура, °C")
    ax.set_title("Центр M01: потребление и температура за первую неделю")
    save(fig, "01_week_consumption_temperature.png")

    d = c.query_df("SELECT toDate(ts_hour) AS d, avg(temp_c) AS temp, sum(energy_kwh_adj) AS kwh "
                   "FROM energy.features_hourly GROUP BY mall_id, d")
    fig, ax = plt.subplots(figsize=(7, 5))
    ax.scatter(d["temp"], d["kwh"] / 1000, s=6, alpha=0.4, color="#0f766e")
    ax.set_xlabel("средняя суточная температура, °C")
    ax.set_ylabel("потребление за сутки, МВт·ч")
    ax.set_title("Зависимость суточного потребления от температуры")
    save(fig, "02_energy_vs_temperature.png")

    s = c.query_df("SELECT mall_id, sum(e_ventilation) AS ventilation, sum(e_lighting) AS lighting, sum(e_hvac) AS hvac, "
                   "sum(e_refrigeration) AS refrigeration, sum(e_elevator) AS elevator, sum(e_other) AS other "
                   "FROM energy.features_hourly GROUP BY mall_id ORDER BY mall_id").set_index("mall_id")
    ax = (s / 1000).plot(kind="bar", stacked=True, figsize=(10, 5), colormap="tab10")
    ax.set_ylabel("МВт·ч за период")
    ax.set_title("Потребление по центрам и типам оборудования")
    save(ax.get_figure(), "03_energy_by_mall_and_type.png")

    f = c.query_df("SELECT ts_hour, actual_kwh, pred_kwh, model FROM energy.forecast WHERE mall_id = 'M01' "
                   "ORDER BY ts_hour LIMIT 168")
    if len(f):
        fig, ax = plt.subplots(figsize=(11, 4))
        ax.plot(f["ts_hour"], f["actual_kwh"], label="факт", color="#1d4ed8")
        ax.plot(f["ts_hour"], f["pred_kwh"], label=f"прогноз ({f['model'].iloc[0]})", color="#d97706")
        ax.set_ylabel("кВт·ч в час")
        ax.legend()
        ax.set_title("Центр M01: факт и прогноз (тестовый период, первые 7 суток)")
        save(fig, "04_forecast_vs_actual.png")

    path = Path(config.REPORTS_DIR) / "metrics.json"
    if path.exists():
        m = json.loads(path.read_text(encoding="utf-8"))
        names = list(m["results"])
        fig, axes = plt.subplots(1, 2, figsize=(11, 4))
        axes[0].bar(names, [m["results"][n]["test"]["rmse"] for n in names], color="#1d4ed8")
        axes[0].set_title("RMSE на тесте, кВт·ч")
        axes[1].bar(names, [m["results"][n]["test"]["mape"] * 100 for n in names], color="#0f766e")
        axes[1].set_title("MAPE на тесте, %")
        for a in axes:
            a.tick_params(axis="x", rotation=20)
        save(fig, "05_model_comparison.png")
        if m.get("feature_importances"):
            imp = sorted(m["feature_importances"].items(), key=lambda x: x[1])
            fig, ax = plt.subplots(figsize=(7, 5))
            ax.barh([k for k, _ in imp], [v for _, v in imp], color="#6d28d9")
            ax.set_title(f"Важность признаков ({m['best_model']})")
            save(fig, "06_feature_importance.png")


if __name__ == "__main__":
    main()
