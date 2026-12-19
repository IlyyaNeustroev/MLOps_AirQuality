CREATE DATABASE IF NOT EXISTS energy;

CREATE TABLE IF NOT EXISTS energy.sensor_readings
(
    ts          DateTime CODEC(DoubleDelta, ZSTD),
    mall_id     LowCardinality(String),
    sensor_id   UInt16,
    zone        LowCardinality(String),
    sensor_type LowCardinality(String),
    power_kw    Float32 CODEC(Gorilla, ZSTD),
    energy_kwh  Float32 CODEC(Gorilla, ZSTD),
    iaq_class   Nullable(UInt8)
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (mall_id, sensor_id, ts);

CREATE TABLE IF NOT EXISTS energy.mall_hourly
(
    ts_hour    DateTime,
    mall_id    LowCardinality(String),
    energy_kwh Float64,
    readings   UInt64
)
ENGINE = SummingMergeTree
PARTITION BY toYYYYMM(ts_hour)
ORDER BY (mall_id, ts_hour);

CREATE MATERIALIZED VIEW IF NOT EXISTS energy.mv_mall_hourly TO energy.mall_hourly AS
SELECT toStartOfHour(ts) AS ts_hour, mall_id, sum(energy_kwh) AS energy_kwh, count() AS readings
FROM energy.sensor_readings
GROUP BY ts_hour, mall_id;

CREATE TABLE IF NOT EXISTS energy.features_hourly
(
    mall_id        LowCardinality(String),
    city           LowCardinality(String),
    ts_hour        DateTime,
    energy_kwh_adj Float64,
    n_readings     UInt32,
    avg_iaq        Nullable(Float64),
    e_ventilation  Nullable(Float64),
    e_lighting     Nullable(Float64),
    e_hvac         Nullable(Float64),
    e_refrigeration Nullable(Float64),
    e_elevator     Nullable(Float64),
    e_other        Nullable(Float64),
    temp_c         Nullable(Float64),
    humidity       Nullable(Float64),
    precip_mm      Nullable(Float64),
    wind_ms        Nullable(Float64),
    cloud_pct      Nullable(Float64),
    local_hour     UInt8,
    dow            UInt8,
    month          UInt8,
    is_weekend     UInt8,
    is_holiday     UInt8,
    lag_168        Nullable(Float64),
    area_factor    Float64
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(ts_hour)
ORDER BY (mall_id, ts_hour);

CREATE TABLE IF NOT EXISTS energy.forecast
(
    mall_id    LowCardinality(String),
    ts_hour    DateTime,
    model      LowCardinality(String),
    actual_kwh Float64,
    pred_kwh   Float64
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(ts_hour)
ORDER BY (mall_id, ts_hour);
