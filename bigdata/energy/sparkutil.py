from pyspark.sql import SparkSession

from . import config

PACKAGES = "org.apache.hadoop:hadoop-aws:3.3.4,com.amazonaws:aws-java-sdk-bundle:1.12.262"


def get_spark(app_name: str) -> SparkSession:
    builder = (
        SparkSession.builder.appName(app_name).master(f"local[{config.SPARK_CORES}]")
        .config("spark.driver.memory", config.SPARK_MEMORY)
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "120")
        .config("spark.memory.fraction", "0.8")
        .config("spark.hadoop.parquet.block.size", str(32 * 1024 * 1024))
        .config("spark.driver.maxResultSize", "1g")
        .config("spark.ui.port", "4040")
    )

    if config.STORAGE_MODE == "s3":
        builder = (
            builder.config("spark.jars.packages", PACKAGES)
            .config("spark.hadoop.fs.s3a.endpoint", config.MINIO_ENDPOINT)
            .config("spark.hadoop.fs.s3a.access.key", config.MINIO_USER)
            .config("spark.hadoop.fs.s3a.secret.key", config.MINIO_PASSWORD)
            .config("spark.hadoop.fs.s3a.path.style.access", "true")
            .config("spark.hadoop.fs.s3a.connection.ssl.enabled", "false")
            .config("spark.hadoop.fs.s3a.impl", "org.apache.hadoop.fs.s3a.S3AFileSystem")
            .config("spark.hadoop.mapreduce.fileoutputcommitter.algorithm.version", "2")
        )

    spark = builder.getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    return spark
