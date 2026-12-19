# DAG пайплайна

```mermaid
flowchart LR
    A[load_weather] --> C[spark_etl]
    B[generate_sensors] --> C
    C --> D[load_clickhouse]
    D --> E[train_model]
    E --> F[load_forecast]
    F --> G[charts + storage_report]
```

Внутри `spark_etl` Spark строит собственный DAG: чтение CSV -> фильтр -> dropDuplicates -> cache -> запись Parquet
и агрегаты -> join с погодой -> оконная функция lag. План сохраняется в `reports/spark_plan.txt`,
а графическое представление доступно в Spark UI (http://localhost:4040, вкладки Jobs и SQL).
