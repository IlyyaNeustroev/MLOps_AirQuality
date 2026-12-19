"""Единый доступ к хранилищу: MinIO (S3) или локальная папка."""
from pathlib import Path

from . import config

_client = None


def _s3():
    global _client
    if _client is None:
        import boto3
        from botocore.config import Config

        _client = boto3.client(
            "s3", endpoint_url=config.MINIO_ENDPOINT,
            aws_access_key_id=config.MINIO_USER, aws_secret_access_key=config.MINIO_PASSWORD,
            region_name="us-east-1", config=Config(signature_version="s3v4"),
        )
    return _client


def ensure_buckets():
    for bucket in (config.BUCKET_RAW, config.BUCKET_CURATED, config.BUCKET_MODELS):
        if config.STORAGE_MODE == "local":
            (Path(config.LOCAL_DIR) / bucket).mkdir(parents=True, exist_ok=True)
            continue
        names = {b["Name"] for b in _s3().list_buckets().get("Buckets", [])}
        if bucket not in names:
            _s3().create_bucket(Bucket=bucket)


def put_bytes(bucket: str, key: str, data: bytes):
    if config.STORAGE_MODE == "local":
        path = Path(config.LOCAL_DIR) / bucket / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    else:
        _s3().put_object(Bucket=bucket, Key=key, Body=data)


def get_bytes(bucket: str, key: str) -> bytes:
    if config.STORAGE_MODE == "local":
        return (Path(config.LOCAL_DIR) / bucket / key).read_bytes()
    return _s3().get_object(Bucket=bucket, Key=key)["Body"].read()


def list_size(bucket: str, prefix: str = ""):
    """Возвращает (число объектов, суммарный размер в байтах)."""
    if config.STORAGE_MODE == "local":
        files = [p for p in (Path(config.LOCAL_DIR) / bucket / prefix).rglob("*") if p.is_file()]
        return len(files), sum(p.stat().st_size for p in files)
    count = total = 0
    for page in _s3().get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            count += 1
            total += obj["Size"]
    return count, total


def uri(bucket: str, key: str = "") -> str:
    """Путь для Spark: s3a://... или file:///..."""
    if config.STORAGE_MODE == "local":
        return "file://" + str((Path(config.LOCAL_DIR) / bucket / key).resolve())
    return f"s3a://{bucket}/{key}"
