"""Настройки отдельного big data пайплайна. Все значения берутся из переменных окружения (.env)."""
import os


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


STORAGE_MODE = env("STORAGE_MODE", "s3")        # s3 (MinIO) или local (папка data/)
LOCAL_DIR = env("LOCAL_DIR", "data")

MINIO_ENDPOINT = env("MINIO_ENDPOINT", "http://minio:9000")
MINIO_USER = env("MINIO_USER")
MINIO_PASSWORD = env("MINIO_PASSWORD")

CH_HOST = env("CH_HOST", "clickhouse")
CH_PORT = int(env("CH_PORT", "8123"))
CH_USER = env("CH_USER", "default")
CH_PASSWORD = env("CH_PASSWORD")
CH_DB = env("CH_DB", "energy")

START_DATE = env("START_DATE", "2025-01-01")
END_DATE = env("END_DATE", "2025-12-31")
INTERVAL_MIN = int(env("INTERVAL_MIN", "5"))     # период опроса датчика, минут
SENSORS_PER_MALL = 100
SEED = int(env("SEED", "42"))
SPARK_MEMORY = env("SPARK_MEMORY", "6g")
SPARK_CORES = env("SPARK_CORES", "4")
REPORTS_DIR = env("REPORTS_DIR", "reports")

BUCKET_RAW = "raw"
BUCKET_CURATED = "curated"
BUCKET_MODELS = "models"
