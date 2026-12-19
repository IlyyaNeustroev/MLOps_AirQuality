"""Шаг 3. Обработка в Spark: CSV -> Parquet, схема, очистка, сжатие, партиции, кэш, признаки."""
import argparse
import contextlib
import io
import json
import time
from pathlib import Path

from pyspark import StorageLevel
from pyspark.sql import Window
from pyspark.sql import functions as F
from pyspark.sql.types import (ByteType, FloatType, ShortType, StringType, StructField, StructType,
                               TimestampType, DoubleType, IntegerType)

from . import config, store
from .malls import HOLIDAYS_MMDD, TYPE_NAMES
from .sparkutil import get_spark

RAW_SCHEMA = StructType([
    StructField("ts", TimestampType(), False),
    StructField("mall_id", StringType(), False),
    StructField("sensor_id", ShortType(), False),
    StructField("zone", StringType(), True),
    StructField("sensor_type", StringType(), True),
    StructField("power_kw", FloatType(), True),
    StructField("energy_kwh", FloatType(), True),
    StructField("iaq_class", ByteType(), True),
])

WEATHER_SCHEMA = StructType([
    StructField("mall_id", StringType()), StructField("ts_hour", TimestampType()),
    StructField("temp_c", DoubleType()), StructField("humidity", DoubleType()),
    StructField("precip_mm", DoubleType()), StructField("wind_ms", DoubleType()),
    StructField("cloud_pct", DoubleType()), StructField("source", StringType()),
])

MALLS_SCHEMA = StructType([
    StructField("mall_id", StringType()), StructField("city", StringType()),
    StructField("lat", DoubleType()), StructField("lon", DoubleType()),
    StructField("utc_offset", IntegerType()), StructField("area_factor", DoubleType()),
])

TS_FMT = "yyyy-MM-dd HH:mm:ss"
MAX_POWER_KW = 500.0


def benchmark_codecs(spark, clean):
    """Сравнение сжатия Parquet на одном месяце одного центра."""
    sample = clean.filter((F.col("mall_id") == "M01") & (F.col("ym") == clean.agg(F.min("ym")).first()[0]))
    sample = sample.persist(StorageLevel.MEMORY_AND_DISK)
    rows = sample.count()
    result = {"rows": rows}
    for codec in ("uncompressed", "snappy", "gzip", "zstd"):
        t0 = time.time()
        path_key = f"bench/{codec}"
        sample.write.mode("overwrite").option("compression", codec).parquet(store.uri(config.BUCKET_CURATED, path_key))
        _, size = store.list_size(config.BUCKET_CURATED, path_key)
        result[codec] = {"size_mb": round(size / 1e6, 2), "write_s": round(time.time() - t0, 1)}
        print(f"  {codec}: {result[codec]}")
    sample.unpersist()
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--bench", action="store_true", help="сравнить кодеки сжатия Parquet")
    p.add_argument("--skip-quality", action="store_true", help="не считать число исходных строк (быстрее)")
    a = p.parse_args()

    Path(config.REPORTS_DIR).mkdir(parents=True, exist_ok=True)
    spark = get_spark("energy-etl")
    t0 = time.time()

    # 1. Чтение CSV.gz с явной схемой (без inferSchema)
    raw = (spark.read.schema(RAW_SCHEMA).option("header", True).option("timestampFormat", TS_FMT)
           .csv(store.uri(config.BUCKET_RAW, "sensors/*/*.csv.gz")))
    raw_cnt = None if a.skip_quality else raw.count()
    print(f"Исходных строк: {raw_cnt}")

    # 2. Очистка: коды сбоев, дубликаты
    valid = raw.filter(F.col("power_kw").isNotNull() & (F.col("power_kw") >= 0) & (F.col("power_kw") <= MAX_POWER_KW))
    clean = (valid.dropDuplicates(["mall_id", "sensor_id", "ts"])
             .withColumn("ym", F.date_format("ts", "yyyyMM"))
             .withColumn("mall_p", F.col("mall_id")))

    # 3. Кэширование на диск (DISK_ONLY): очищенные данные используются несколько раз, а оперативная память остаётся для вычислений
    clean.persist(StorageLevel.DISK_ONLY)
    clean_cnt = clean.count()
    print(f"После очистки: {clean_cnt}")

    # 4. Parquet + сжатие zstd + партиционирование по центру и месяцу
    (clean.repartition(120, "mall_p", "ym").write.mode("overwrite").option("compression", "zstd")
     .partitionBy("mall_p", "ym").parquet(store.uri(config.BUCKET_CURATED, "sensor_readings")))
    print(f"sensor_readings записаны, {time.time() - t0:.0f} с")

    # 5. Почасовая витрина
    expected = config.SENSORS_PER_MALL * 60 // config.INTERVAL_MIN
    aggs = [F.sum("energy_kwh").alias("energy_kwh"), F.count("*").alias("n_readings"), F.avg("iaq_class").alias("avg_iaq")]
    aggs += [F.sum(F.when(F.col("sensor_type") == t, F.col("energy_kwh"))).alias(f"e_{t}") for t in TYPE_NAMES]
    hourly = clean.groupBy("mall_id", F.date_trunc("hour", "ts").alias("ts_hour")).agg(*aggs)
    scale = F.lit(float(expected)) / F.col("n_readings")
    hourly = hourly.withColumn("energy_kwh_adj", F.col("energy_kwh") * scale)
    for t in TYPE_NAMES:
        hourly = hourly.withColumn(f"e_{t}", F.col(f"e_{t}") * scale)

    # 6. Погода и справочник центров
    weather = (spark.read.schema(WEATHER_SCHEMA).option("header", True).option("timestampFormat", TS_FMT)
               .csv(store.uri(config.BUCKET_RAW, "weather/weather.csv")))
    malls = spark.read.schema(MALLS_SCHEMA).option("header", True).csv(store.uri(config.BUCKET_RAW, "dimensions/malls.csv"))

    local_ts = (F.col("ts_hour").cast("long") + F.col("utc_offset") * 3600).cast("timestamp")
    feat = (hourly.join(weather.drop("source"), ["mall_id", "ts_hour"], "left")
            .join(malls.select("mall_id", "city", "utc_offset", "area_factor"), "mall_id")
            .withColumn("local_ts", local_ts)
            .withColumn("local_hour", F.hour("local_ts"))
            .withColumn("dow", F.dayofweek("local_ts"))
            .withColumn("month", F.month("local_ts"))
            .withColumn("is_weekend", F.col("dow").isin(1, 7).cast("int"))
            .withColumn("is_holiday", F.date_format("local_ts", "MM-dd").isin(HOLIDAYS_MMDD).cast("int")))

    w = Window.partitionBy("mall_id").orderBy("ts_hour")
    feat = feat.withColumn("lag_168", F.lag("energy_kwh_adj", 168).over(w))
    cols = (["mall_id", "city", "ts_hour", "energy_kwh_adj", "n_readings", "avg_iaq"] + [f"e_{t}" for t in TYPE_NAMES]
            + ["temp_c", "humidity", "precip_mm", "wind_ms", "cloud_pct", "local_hour", "dow", "month",
               "is_weekend", "is_holiday", "lag_168", "area_factor"])
    feat = feat.select(*cols)

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        feat.explain(mode="formatted")
    (Path(config.REPORTS_DIR) / "spark_plan.txt").write_text(buf.getvalue(), encoding="utf-8")

    feat.repartition(1).write.mode("overwrite").option("compression", "zstd").parquet(
        store.uri(config.BUCKET_CURATED, "features_hourly"))
    feat_cnt = spark.read.parquet(store.uri(config.BUCKET_CURATED, "features_hourly")).count()
    print(f"features_hourly: {feat_cnt} строк")

    report = {"raw_rows": raw_cnt, "clean_rows": clean_cnt,
              "removed_rows": None if raw_cnt is None else raw_cnt - clean_cnt,
              "features_rows": feat_cnt, "elapsed_s": round(time.time() - t0, 1)}
    if a.bench:
        report["codec_benchmark"] = benchmark_codecs(spark, clean)
    (Path(config.REPORTS_DIR) / "etl_quality.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))

    clean.unpersist()
    spark.stop()


if __name__ == "__main__":
    main()
