"""Справочники: торговые центры, типы датчиков, праздники."""

MALLS = [
    {"mall_id": "M01", "city": "Москва", "lat": 55.75, "lon": 37.62, "utc_offset": 3, "area_factor": 1.35},
    {"mall_id": "M02", "city": "Санкт-Петербург", "lat": 59.94, "lon": 30.31, "utc_offset": 3, "area_factor": 1.20},
    {"mall_id": "M03", "city": "Екатеринбург", "lat": 56.84, "lon": 60.61, "utc_offset": 5, "area_factor": 1.05},
    {"mall_id": "M04", "city": "Новосибирск", "lat": 55.03, "lon": 82.92, "utc_offset": 7, "area_factor": 1.00},
    {"mall_id": "M05", "city": "Казань", "lat": 55.79, "lon": 49.12, "utc_offset": 3, "area_factor": 0.95},
    {"mall_id": "M06", "city": "Нижний Новгород", "lat": 56.33, "lon": 44.00, "utc_offset": 3, "area_factor": 0.90},
    {"mall_id": "M07", "city": "Челябинск", "lat": 55.16, "lon": 61.40, "utc_offset": 5, "area_factor": 0.90},
    {"mall_id": "M08", "city": "Самара", "lat": 53.20, "lon": 50.15, "utc_offset": 4, "area_factor": 0.85},
    {"mall_id": "M09", "city": "Краснодар", "lat": 45.04, "lon": 38.98, "utc_offset": 3, "area_factor": 1.10},
    {"mall_id": "M10", "city": "Тюмень", "lat": 57.15, "lon": 65.53, "utc_offset": 5, "area_factor": 0.80},
]

# тип датчика: (количество на центр, номинальная мощность кВт, зоны)
SENSOR_PLAN = [
    ("ventilation", 40, 10.0, ["atrium", "food_court", "corridor", "parking"]),
    ("lighting", 20, 6.0, ["atrium", "corridor", "shops", "parking"]),
    ("hvac", 20, 30.0, ["atrium", "shops", "food_court", "offices"]),
    ("refrigeration", 10, 12.0, ["food_court", "supermarket"]),
    ("elevator", 5, 4.0, ["atrium"]),
    ("other", 5, 3.0, ["technical"]),
]
TYPE_NAMES = [p[0] for p in SENSOR_PLAN]

# фиксированные праздничные даты (месяц-день), упрощённо для любого года
HOLIDAYS_MMDD = ["01-01", "01-02", "01-03", "01-04", "01-05", "01-06", "01-07", "01-08",
                 "02-23", "03-08", "05-01", "05-09", "06-12", "11-04", "12-31"]
