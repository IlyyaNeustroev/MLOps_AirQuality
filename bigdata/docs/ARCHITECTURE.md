# Архитектура (один узел вычислений)

```mermaid
flowchart LR
    W[Open-Meteo API\nпогода 10 городов] --> RAW
    G[Генератор датчиков\n10 ТЦ x 100 датчиков] --> RAW
    subgraph RustFS [RustFS: объектное хранилище]
        RAW[(raw: CSV.gz)]
        CUR[(curated: Parquet zstd,\nпартиции mall/month)]
        MOD[(models: Spark ML)]
    end
    RAW --> SPARK[Apache Spark\nPySpark local mode]
    SPARK --> CUR
    CUR --> CH[(ClickHouse\nMergeTree + MV)]
    CUR --> ML[Spark MLlib\nGBT / RF / Linear]
    ML --> MOD
    ML --> CUR
    CH --> VIZ[Графики и Grafana]
```

Все компоненты работают в Docker на одном компьютере (один узел). Аналоги в Yandex Cloud:
RustFS — Object Storage, Spark — Data Proc, ClickHouse — Managed ClickHouse.
