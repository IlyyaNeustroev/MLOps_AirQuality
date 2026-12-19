"""Необязательный DAG для Apache Airflow (если Airflow запущен в той же среде, где доступны модули energy)."""
from datetime import datetime

from airflow import DAG
from airflow.operators.bash import BashOperator

with DAG("energy_pipeline", start_date=datetime(2026, 1, 1), schedule=None, catchup=False,
         tags=["bigdata", "energy"]) as dag:
    weather = BashOperator(task_id="load_weather", bash_command="cd /work && python -m energy.weather")
    generate = BashOperator(task_id="generate_sensors", bash_command="cd /work && python -m energy.generator")
    etl = BashOperator(task_id="spark_etl", bash_command="cd /work && python -m energy.etl")
    load = BashOperator(task_id="load_clickhouse", bash_command="cd /work && python -m energy.load_clickhouse")
    train = BashOperator(task_id="train_model", bash_command="cd /work && python -m energy.train")
    forecast = BashOperator(task_id="load_forecast", bash_command="cd /work && python -m energy.load_clickhouse --forecast-only")
    charts = BashOperator(task_id="charts", bash_command="cd /work && python -m energy.charts")

    [weather, generate] >> etl >> load >> train >> forecast >> charts
