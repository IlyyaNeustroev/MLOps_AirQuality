"""Шаг 5. Обучение моделей прогноза энергопотребления (Spark MLlib)."""
import json
import time
from pathlib import Path

from pyspark.ml import Pipeline
from pyspark.ml.evaluation import RegressionEvaluator
from pyspark.ml.feature import StringIndexer, VectorAssembler
from pyspark.ml.regression import GBTRegressor, LinearRegression, RandomForestRegressor
from pyspark.sql import functions as F

from . import config, store
from .sparkutil import get_spark

LABEL = "energy_kwh_adj"
NUMERIC = ["temp_c", "humidity", "precip_mm", "wind_ms", "cloud_pct", "local_hour", "dow", "month",
           "is_weekend", "is_holiday", "lag_168", "area_factor"]
FEATURES = NUMERIC + ["mall_idx"]


def evaluate(pred, label=LABEL, col="prediction"):
    out = {}
    for name in ("rmse", "mae", "r2"):
        out[name] = RegressionEvaluator(labelCol=label, predictionCol=col, metricName=name).evaluate(pred)
    mape = pred.filter(F.col(label) > 0).agg(F.avg(F.abs((F.col(label) - F.col(col)) / F.col(label)))).first()[0]
    out["mape"] = mape
    return {k: round(float(v), 4) for k, v in out.items()}


def main():
    Path(config.REPORTS_DIR).mkdir(parents=True, exist_ok=True)
    spark = get_spark("energy-train")

    df = spark.read.parquet(store.uri(config.BUCKET_CURATED, "features_hourly"))
    df = (df.withColumn(LABEL, F.col(LABEL).cast("double")).withColumn("t", F.col("ts_hour").cast("long"))
          .dropna(subset=[LABEL] + NUMERIC))

    t_min, t_max = df.agg(F.min("t"), F.max("t")).first()
    c1 = t_min + int((t_max - t_min) * 0.70)
    c2 = t_min + int((t_max - t_min) * 0.85)
    train = df.filter(F.col("t") < c1).cache()
    val = df.filter((F.col("t") >= c1) & (F.col("t") < c2)).cache()
    test = df.filter(F.col("t") >= c2).cache()
    sizes = {"train": train.count(), "val": val.count(), "test": test.count()}
    print("Размеры выборок (разбиение по времени):", sizes)

    indexer = StringIndexer(inputCol="mall_id", outputCol="mall_idx", handleInvalid="keep")
    assembler = VectorAssembler(inputCols=FEATURES, outputCol="features", handleInvalid="skip")
    estimators = {
        "GBT": GBTRegressor(featuresCol="features", labelCol=LABEL, maxIter=80, maxDepth=6, stepSize=0.1, seed=config.SEED),
        "RandomForest": RandomForestRegressor(featuresCol="features", labelCol=LABEL, numTrees=100, maxDepth=10, seed=config.SEED),
        "Linear": LinearRegression(featuresCol="features", labelCol=LABEL),
    }

    results, fitted = {}, {}
    baseline_val = evaluate(val.withColumn("prediction", F.col("lag_168")))
    baseline_test = evaluate(test.withColumn("prediction", F.col("lag_168")))
    results["Baseline_lag168"] = {"train_s": 0.0, "val": baseline_val, "test": baseline_test}

    for name, est in estimators.items():
        t0 = time.time()
        model = Pipeline(stages=[indexer, assembler, est]).fit(train)
        elapsed = round(time.time() - t0, 1)
        results[name] = {"train_s": elapsed,
                         "val": evaluate(model.transform(val)),
                         "test": evaluate(model.transform(test))}
        fitted[name] = model
        print(f"{name}: обучение {elapsed} с, val {results[name]['val']}, test {results[name]['test']}")

    best = min(fitted, key=lambda n: results[n]["val"]["rmse"])
    best_model = fitted[best]
    best_model.write().overwrite().save(store.uri(config.BUCKET_MODELS, "energy_best"))

    importances = None
    last = best_model.stages[-1]
    if hasattr(last, "featureImportances"):
        importances = {f: round(float(v), 4) for f, v in zip(FEATURES, last.featureImportances.toArray())}

    pred = (best_model.transform(test)
            .select("mall_id", "ts_hour", F.col(LABEL).alias("actual_kwh"), F.col("prediction").alias("pred_kwh"))
            .withColumn("model", F.lit(best)))
    pred.repartition(1).write.mode("overwrite").option("compression", "zstd").parquet(
        store.uri(config.BUCKET_CURATED, "forecast"))

    metrics = {"split_sizes": sizes, "features": FEATURES, "best_model": best, "results": results,
               "feature_importances": importances}
    (Path(config.REPORTS_DIR) / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Лучшая модель по RMSE на валидации: {best}. Метрики сохранены в {config.REPORTS_DIR}/metrics.json")
    spark.stop()


if __name__ == "__main__":
    main()
