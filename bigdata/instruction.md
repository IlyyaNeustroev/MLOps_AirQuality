# Пошаговая инструкция: big data пайплайн энергопотребления (версия 2)


Все команды выполняются в терминале VS Code (меню «Терминал» → «Создать терминал»), это PowerShell. Копируйте команды по одной.

> **Важно.** Во всех командах `docker compose` вы должны находиться в папке `C:\AIRFlow\MLOps_AirQuality\bigdata`, а не в корне репозитория. В корне лежит `docker-compose.yml` старого проекта: если запустить его, поднимутся лишние контейнеры (`air_quality_db`, `air_quality_main`, `air_quality_ml`) и займут порты 5000, 5001 и 5432.

---

## Часть 1. Подготовка компьютера


```powershell
docker version
docker compose version
```
В выводе `docker version` должен быть блок `Server:`. Если вместо него ошибка `open //./pipe/dockerDesktopLinuxEngine`, значит Docker Desktop ещё не запущен: подождите или запустите его заново.

**Шаг 3.** Если вы раньше случайно запускали Docker в корне репозитория, остановите старые контейнеры:

```powershell
cd C:\AIRFlow\MLOps_AirQuality
docker compose ps
docker compose down
```
Если `docker compose ps` показывает пустую таблицу, ничего делать не нужно.

**Шаг 4.** Проверьте свободное место на диске C: нужно не меньше **30 ГБ** для полного года данных или **5 ГБ** для проверочного запуска на 14 дней.

**Шаг 5 (рекомендуется).** Выделите Docker больше памяти. Создайте файл `C:\Users\<ваше_имя>\.wslconfig`:

```
[wsl2]
memory=10GB
processors=4
```
Затем выполните `wsl --shutdown` и снова запустите Docker Desktop. При 8 ГБ оперативной памяти поставьте `memory=5GB`, а в `.env` ниже `SPARK_MEMORY=2g`.

---

## Часть 2. Ветка Git и папка проекта

**Шаг 6.** Клонируйте репозиторий

---

## Часть 3. Пароли

**Шаг 9.** Перейдите в папку и создайте файл настроек:

```powershell
cd C:\AIRFlow\MLOps_AirQuality\bigdata
Copy-Item .env.example .env
code .env
```

**Шаг 10.** Замените три пароля (`MINIO_PASSWORD`, `CH_PASSWORD`, `GRAFANA_PASSWORD`) на свои

**Шаг 11.** Проверьте, что Git не видит `.env`:

```powershell
git status
```
Файла `.env` в списке изменений быть не должно.

---

## Часть 4. Запуск инфраструктуры

**Шаг 12.** Убедитесь, что вы в папке `bigdata`, и запустите сервисы:

```powershell
cd C:\AIRFlow\MLOps_AirQuality\bigdata
docker compose up -d --build
```
Первый раз это займёт 10–15 минут

**Шаг 13.** Проверьте контейнеры:

```powershell
docker compose ps
```
В таблице должны быть три сервиса: `s3`, `clickhouse` и `app` в состоянии `running`. Если вместо них `air_quality_...`, вы находитесь не в той папке (см. шаг 3).

**Шаг 14.** Откройте консоль хранилища: http://localhost:9001/rustfs/console/auth/login/ и войдите с `MINIO_USER` и `MINIO_PASSWORD` из `.env`. Пока оно пустое.

**Шаг 15.** Проверьте ClickHouse:

```powershell
curl.exe http://localhost:8123/ping
```
Ответ: `Ok.`

---

## Часть 5. Проверочный запуск на малом объёме (14 дней)

**Шаг 16. Погода и справочник центров.**

```powershell
docker compose exec app python -m energy.weather --start 2025-01-01 --end 2025-01-14
```
Вы увидите 10 строк вида `M01 Москва: 336 часов из Open-Meteo` и итог `Готово: weather.csv (3360 строк)...`. Если интернета нет, скрипт использует синтетическую погоду и сообщит об этом. В консоли хранилища появится бакет `raw` с папками `weather` и `dimensions`.

**Шаг 17. Генерация данных датчиков.**

```powershell
docker compose exec app python -m energy.generator --start 2025-01-01 --end 2025-01-14
```
Вы увидите `Центров: 10, дней: 14, файлов: 140, строк в сутки на центр: 28800`, прогресс и итог `Готово: 140 файлов, ~4 000 000 строк`. В бакете `raw/sensors/` появятся папки `mall_id=M01` … `mall_id=M10`.

**Шаг 18. Обработка в Spark.** Откройте в браузере http://localhost:4040 (страница работает, только пока идёт обработка) и запустите:

```powershell
docker compose exec app python -m energy.etl --bench
```

**Шаг 19. Загрузка в ClickHouse.**

```powershell
docker compose exec app python -m energy.load_clickhouse
```.

**Шаг 20. Проверка данных запросом** (подставьте свои `CH_USER` и `CH_PASSWORD`):

```powershell
docker compose exec clickhouse clickhouse-client --user energy_user --password ВАШ_ПАРОЛЬ --query "SELECT mall_id, count() AS rows, round(sum(energy_kwh)) AS kwh FROM energy.sensor_readings GROUP BY mall_id ORDER BY mall_id"
```
**Шаг 21. Обучение модели.**

```powershell
docker compose exec app python -m energy.train
```

**Шаг 22. Прогноз, отчёт о хранении и графики.**

```powershell
docker compose exec app python -m energy.load_clickhouse --forecast-only
docker compose exec app python -m energy.storage_report
docker compose exec app python -m energy.charts
```
В `reports\` появятся `storage_report.md` (размеры: CSV, Parquet, ClickHouse) и папка `figures\` с шестью картинками.

Если шаги 16–22 прошли без ошибок, пайплайн работает.

---

## Часть 6. Полный запуск (год данных)

**Шаг 23.** Запустите весь пайплайн одной командой

```powershell
docker compose exec app python -m energy.run_pipeline --start 2025-01-01 --end 2025-12-31
```
Скрипт последовательно выполнит все шаги и запишет время каждого в `reports\pipeline_log.jsonl`. Объём: около 105 миллионов строк (1000 датчиков × каждые 5 минут × 365 дней). По грубой оценке это от 1 до 3 часов. Если Spark не справляется, в `.env` поставьте `SPARK_MEMORY=3g`, выполните `docker compose up -d` (пересоздаст контейнер) и повторите.

**Шаг 24.** После завершения откройте `reports\metrics.json` и `reports\figures\`: это ваши итоговые результаты. Повторите запрос из шага 20, чтобы убедиться, что данные за год загрузились.

---

## Часть 7. Дашборд Grafana

**Шаг 25.** Запустите Grafana:

```powershell
docker compose --profile viz up -d grafana
```
Откройте http://localhost:3000 и войдите с `GRAFANA_USER` и `GRAFANA_PASSWORD`.

**Шаг 26.** Connections → Data sources → Add data source → **ClickHouse**. Server address: `clickhouse`, порт `9000` (Native), логин и пароль из `.env`, база `energy`. Нажмите Save & test.

**Шаг 27.** Создайте дашборд (Dashboards → New → Add visualization) с запросом:

```sql
SELECT ts_hour AS time, mall_id, energy_kwh_adj FROM energy.features_hourly WHERE $__timeFilter(ts_hour) ORDER BY ts_hour
```
Сделайте скриншот для отчёта.

---

