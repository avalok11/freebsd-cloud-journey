#!/usr/bin/env python3
"""Генератор синтетических данных о продажах сети пекарен «Хлебушек».

Создаёт набор CSV-файлов со справочниками и фактами, который затем грузится
в PostgreSQL через \\copy (см. load-data.sh). Разбор модели — в
docs/phase-2/10-analytics-plan.md, разделы 2 и 3.

Только стандартная библиотека: генератор должен запускаться на любой машине
без установки зависимостей и без virtualenv.

Примеры:
    python3 generate-sales.py --out ../data
    python3 generate-sales.py --out /tmp/hlebushki --scale 0.02   # быстрый прогон
"""

import argparse
import csv
import os
import random
import sys
from datetime import date, datetime, timedelta

# --------------------------------------------------------------------------
# Параметры модели
# --------------------------------------------------------------------------

DEFAULT_SEED = 20260301

YEARS = (2025, 2026)
MONTHS = (3, 4, 5)                     # март-май двух лет

# Кусты: 4 + 3 + 3 точки
CLUSTERS = [
    ("CL-01", "Центральный", "Москва"),
    ("CL-02", "Северный", "Москва"),
    ("CL-03", "Южный", "Москва"),
]

# Точки: (код, название, индекс куста, формат, когда открылась)
STORES = [
    ("ST-01", "Хлебушек на Тверской", 0, "кофейня", "2019-03-12"),
    ("ST-02", "Хлебушек на Столешникова", 0, "пекарня", "2020-09-01"),
    ("ST-03", "Хлебушек на Арбат", 0, "кофейня", "2018-06-20"),
    ("ST-04", "Хлебушек в Чистых прудах", 0, "пекарня", "2022-02-14"),
    ("ST-05", "Хлебушек на Соколе", 1, "пекарня", "2019-11-05"),
    ("ST-06", "Хлебушек на Соколиной", 1, "кофейня", "2023-04-18"),
    ("ST-07", "Хлебушек в Медведково", 1, "пекарня", "2021-08-09"),
    ("ST-08", "Хлебушек на Профсоюзной", 2, "кофейня", "2020-02-24"),
    ("ST-09", "Хлебушек в Ясенево", 2, "пекарня", "2024-05-30"),
    ("ST-10", "Хлебушек на Мичуринском", 2, "кофейня", "2025-09-08"),
]

# Должности
POSITIONS = [
    ("trainee", "Стажёр", 1, 220.0),
    ("cashier", "Кассир-бариста", 2, 350.0),
    ("senior", "Старший смены", 3, 480.0),
]

# Вымышленные фамилии и имена (персональных данных в проекте быть не должно)
LAST_NAMES = [
    "Белова", "Громов", "Дорофеева", "Ерёмин", "Жукова", "Зимин", "Ильина",
    "Ковалёв", "Лебедева", "Морозов", "Нестерова", "Ольхина", "Панов",
    "Рыбина", "Соколова", "Тихонова", "Усанова", "Фёдорова", "Чернова",
    "Шилова",
]
FIRST_NAMES = [
    "Арина", "Богдан", "Вера", "Глеб", "Дарья", "Егор", "Жанна", "Захар",
    "Ирина", "Кирилл", "Лidia", "Марат", "Нина", "Олег", "Полина", "Роман",
    "Софья", "Тимур", "Ульяна", "Ярослав",
]

# Должность кассира в точке: 1 стажёр, 2 кассира, 1 старший
STORE_CREW = [("trainee", 1), ("cashier", 2), ("senior", 1)]

# График: сколько смен из семи дней кассир работает (5/2 или 2/2)
SHIFT_PATTERNS = [5, 2]

# Модель спроса
BASE_CHECKS_PER_DAY = 400
DOW_FACTOR = {1: 0.85, 2: 0.88, 3: 0.90, 4: 0.95, 5: 1.15, 6: 1.35, 7: 1.10}
MONTH_FACTOR = {3: 1.00, 4: 0.97, 5: 0.93}
HOLIDAY_FACTOR = {(3, 8): 0.90, (5, 1): 0.80, (5, 9): 0.85}
YEAR_TREND = {2025: 1.00, 2026: 1.08}
STORE_FACTOR = {}                      # заполняется случайно один раз на точку

# Часовой профиль продаж (веса по часам; вне списка — ноль)
HOUR_WEIGHTS = {
    7: 9, 8: 16, 9: 12, 10: 8, 11: 6, 12: 9, 13: 10, 14: 8,
    15: 6, 16: 6, 17: 9, 18: 14, 19: 12, 20: 8, 21: 5,
}

# Способы оплаты и их доли
PAY_METHODS = [("card", 0.60), ("sbp", 0.25), ("cash", 0.15)]

# Вероятности категорий в чеке
P_MAIN = 0.75      # сэндвич или слойка
P_COFFEE = 0.45
P_COLD = 0.12
P_SWEET = 0.30
P_PIROZHKI = 0.25
P_TORT = 0.02
P_PIE = 0.01

P_TAKEAWAY = 0.65
P_TWO_PAYMENTS = 0.13
P_QTY2 = 0.10
P_REFUND = 0.008

PART_OF_DAY = {}
for _h in range(24):
    if _h < 6:
        PART_OF_DAY[_h] = "ночь"
    elif _h < 11:
        PART_OF_DAY[_h] = "утро"
    elif _h < 16:
        PART_OF_DAY[_h] = "обед"
    elif _h < 22:
        PART_OF_DAY[_h] = "вечер"
    else:
        PART_OF_DAY[_h] = "ночь"


def is_holiday(d):
    """Праздники РФ, попадающие в наши периоды (март-май)."""
    return (d.month, d.day) in HOLIDAY_FACTOR


def iter_days():
    """Все дни двух периодов по возрастанию даты."""
    for year in YEARS:
        for month in MONTHS:
            d = date(year, month, 1)
            while d.month == month:
                yield d
                d += timedelta(days=1)


def load_menu(path):
    """Читает menu.csv → (категории, товары)."""
    categories = {}
    products = []
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            code = row["category_code"]
            if code not in categories:
                categories[code] = (row["category_name"], len(categories) + 1)
            products.append({
                "id": len(products) + 1,
                "sku": row["sku"],
                "name": row["name"],
                "category_id": categories[code][1],
                "price": float(row["price"]),
            })
    return categories, products


def build_cashiers(rng, stores):
    """По 4 сотрудника на точку: код, имя, должность, найм, график, увольнение."""
    crew = []
    n = 0
    for store_idx, store in enumerate(stores):
        for role, count in STORE_CREW:
            for _ in range(count):
                n += 1
                last = LAST_NAMES[(n * 7 + store_idx) % len(LAST_NAMES)]
                first = FIRST_NAMES[(n * 11 + store_idx * 3) % len(FIRST_NAMES)]
                hired = date(2023, 1, 10) + timedelta(days=rng.randrange(0, 900))
                fired = None
                # Часть сотрудников увольняется в 2026 — состав меняется
                if n % 10 == 0:
                    fired = date(2026, 4, 1) + timedelta(days=rng.randrange(0, 40))
                crew.append({
                    "id": n,
                    "code": "CASH-%03d" % n,
                    "name": "%s %s" % (last, first),
                    "store_id": store_idx + 1,
                    "position_code": role,
                    "hired_date": hired,
                    "fired_date": fired,
                    "pattern": SHIFT_PATTERNS[(n + store_idx) % len(SHIFT_PATTERNS)],
                    "offset": (n * 3) % 7,
                    "weight": {"trainee": 0.10, "cashier": 0.45, "senior": 0.45}[role],
                })
    return crew


def store_open(store, day):
    """Точка работает с момента открытия."""
    return day >= store["opened_date"]


def cashier_works(cashier, day, day_index):
    """Работает ли кассир в этот день: график, найм, увольнение."""
    if day < cashier["hired_date"]:
        return False
    if cashier["fired_date"] and day >= cashier["fired_date"]:
        return False
    return (day_index + cashier["offset"]) % 7 < cashier["pattern"]


def build_basket(rng, by_cat):
    """Набор позиций чека по категориям."""
    items = [rng.choice(by_cat["bread"])]
    if rng.random() < P_MAIN:
        items.append(rng.choice(by_cat["main"]))
    if rng.random() < P_COFFEE:
        items.append(rng.choice(by_cat["coffee"]))
    if rng.random() < P_COLD:
        items.append(rng.choice(by_cat["cold"]))
    if rng.random() < P_SWEET:
        items.append(rng.choice(by_cat["sweet"]))
    if rng.random() < P_PIROZHKI:
        items.append(rng.choice(by_cat["pirozhki"]))
    if rng.random() < P_TORT:
        items.append(rng.choice(by_cat["tort"]))
    if rng.random() < P_PIE:
        items.append(rng.choice(by_cat["pie"]))
    return items


def weighted_choice(rng, options):
    """Выбор из [(значение, вес), ...]."""
    total = sum(w for _, w in options)
    pick = rng.random() * total
    acc = 0.0
    for value, weight in options:
        acc += weight
        if pick <= acc:
            return value
    return options[-1][0]


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description="Генератор данных сети пекарен «Хлебушек»")
    ap.add_argument("--out", default="data", help="каталог для CSV (по умолчанию data)")
    ap.add_argument("--menu", default=None, help="путь к menu.csv (по умолчанию рядом со скриптом)")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED, help="seed генератора")
    ap.add_argument("--scale", type=float, default=1.0,
                    help="доля объёма (1.0 — полный, 0.05 — быстрый тест)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    menu_path = args.menu or os.path.join(here, "menu.csv")
    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)

    rng = random.Random(args.seed)
    categories, products = load_menu(menu_path)

    # --- группировка товаров по категориям для наполнения чека ---
    cat_by_code = {code: idx for code, (_, idx) in categories.items()}
    by_cat = {
        "bread": [p for p in products if p["category_id"] == cat_by_code["bread"]],
        "main": [p for p in products
                 if p["category_id"] in (cat_by_code["sandwiches"], cat_by_code["layka"])],
        "coffee": [p for p in products if p["category_id"] == cat_by_code["coffee"]],
        "cold": [p for p in products if p["category_id"] == cat_by_code["cold"]],
        "sweet": [p for p in products
                  if p["category_id"] in (cat_by_code["cakes"], cat_by_code["pasta"])],
        "pirozhki": [p for p in products if p["category_id"] == cat_by_code["pirozhki"]],
        "tort": [p for p in products if p["category_id"] == cat_by_code["tort"]],
        "pie": [p for p in products if p["category_id"] == cat_by_code["pie"]],
    }
    for key, items in by_cat.items():
        if not items:
            sys.exit("Ошибка: категория %s пуста в menu.csv" % key)

    # --- справочники ---
    stores = []
    for idx, (code, name, cl_idx, fmt, opened) in enumerate(STORES):
        stores.append({
            "id": idx + 1,
            "code": code,
            "name": name,
            "cluster_id": cl_idx + 1,
            "city": CLUSTERS[cl_idx][2],
            "address": "ул. %s, %d" % (["Тверская", "Столешникова", "Арбат",
                                        "Чистые пруды", "Сокол", "Соколиная",
                                        "Мичуринский", "Профсоюзная", "Ясенево",
                                        "Чертановская"][idx], 10 + idx * 3),
            "opened_date": date.fromisoformat(opened),
            "format": fmt,
        })
        STORE_FACTOR[code] = 0.85 + rng.random() * 0.30

    crew = build_cashiers(rng, stores)
    pos_index = {code: i + 1 for i, (code, _, _, _) in enumerate(POSITIONS)}

    days = list(iter_days())
    dim_date_rows = []
    for d in days:
        iso = d.isocalendar()
        dim_date_rows.append([
            d.isoformat(), d.year, (d.month - 1) // 3 + 1, d.month,
            iso[1], iso[2],
            "true" if d.isoweekday() >= 6 else "false",
            "true" if is_holiday(d) else "false",
        ])

    # --- генерация фактов ---
    sale_rows = []
    item_rows = []
    pay_rows = []
    sale_id = 0
    item_id = 0
    pay_id = 0
    sale_no = 0
    hour_choices = list(HOUR_WEIGHTS.items())
    hour_weights = [w for _, w in hour_choices]
    hours = [h for h, _ in hour_choices]

    total_days = len(days)
    for day_index, day in enumerate(days):
        for store in stores:
            if not store_open(store, day):
                continue
            active_crew = [c for c in crew
                           if c["store_id"] == store["id"] and cashier_works(c, day, day_index)]
            if not active_crew:
                continue

            checks = BASE_CHECKS_PER_DAY * args.scale
            checks *= DOW_FACTOR[day.isoweekday()]
            checks *= MONTH_FACTOR[day.month]
            checks *= HOLIDAY_FACTOR.get((day.month, day.day), 1.0)
            checks *= YEAR_TREND[day.year]
            checks *= STORE_FACTOR[store["code"]]
            n_checks = max(1, int(round(checks)))

            for _ in range(n_checks):
                cashier = weighted_choice(rng, [(c, c["weight"]) for c in active_crew])
                hour = weighted_choice(rng, [(h, w) for h, w in hour_choices])
                minute = rng.randrange(0, 60)
                second = rng.randrange(0, 60)
                ts = datetime(day.year, day.month, day.day, hour, minute, second)

                basket = build_basket(rng, by_cat)
                items_count = 0
                total = 0.0
                lines = []
                for line_no, product in enumerate(basket, start=1):
                    qty = 2 if rng.random() < P_QTY2 else 1
                    amount = round(qty * product["price"], 2)
                    items_count += 1
                    total += amount
                    lines.append((line_no, product["id"], qty, product["price"], amount))

                sale_id += 1
                sale_no += 1
                order_type = "takeaway" if rng.random() < P_TAKEAWAY else "dine_in"
                sale_rows.append([
                    sale_id, "S-%s-%07d" % (store["code"], sale_no), ts.isoformat(sep=" "),
                    day.isoformat(), hour, store["id"], cashier["id"], order_type,
                    items_count, round(total, 2), "closed", "",
                ])
                for line_no, product_id, qty, price, amount in lines:
                    item_id += 1
                    item_rows.append([item_id, sale_id, line_no, product_id, qty, price, amount])

                # платежи
                method = weighted_choice(rng, PAY_METHODS)
                pay_id += 1
                pay_rows.append([pay_id, sale_id, method, round(total, 2)])
                if rng.random() < P_TWO_PAYMENTS:
                    other = weighted_choice(rng, [(m, w) for m, w in PAY_METHODS if m != method])
                    split = round(total * rng.uniform(0.3, 0.7), 2)
                    pay_id += 1
                    pay_rows.append([pay_id, sale_id, other, round(total - split, 2)])

                # возврат: отдельный чек со ссылкой на исходный
                if rng.random() < P_REFUND:
                    sale_id += 1
                    sale_no += 1
                    ref_total = round(total * rng.uniform(0.5, 1.0), 2)
                    ref_items = max(1, len(lines) - rng.randrange(0, 2))
                    sale_rows.append([
                        sale_id, "R-%s-%07d" % (store["code"], sale_no),
                        ts.isoformat(sep=" "), day.isoformat(), hour, store["id"],
                        cashier["id"], order_type, ref_items, ref_total, "refunded", sale_id - 1,
                    ])
                    for line_no, product_id, qty, price, amount in lines[:ref_items]:
                        item_id += 1
                        item_rows.append([item_id, sale_id, line_no, product_id, qty, price, amount])
                    pay_id += 1
                    pay_rows.append([pay_id, sale_id, method, ref_total])

        if not args.quiet and (day_index + 1) % 20 == 0:
            print("  %s — чеков: %d" % (day.isoformat(), sale_id), file=sys.stderr)

    # --- пишем справочники ---
    write_csv(os.path.join(out_dir, "dim_cluster.csv"),
              ["id", "code", "name", "city"],
              [[i + 1, code, name, city] for i, (code, name, city) in enumerate(CLUSTERS)])

    write_csv(os.path.join(out_dir, "dim_store.csv"),
              ["id", "code", "name", "cluster_id", "city", "address",
               "opened_date", "format", "is_active"],
              [[s["id"], s["code"], s["name"], s["cluster_id"], s["city"], s["address"],
                s["opened_date"].isoformat(), s["format"], "true"] for s in stores])

    write_csv(os.path.join(out_dir, "dim_position.csv"),
              ["id", "code", "name", "grade_level", "base_hourly_rate"],
              [[i + 1, code, name, grade, rate]
               for i, (code, name, grade, rate) in enumerate(POSITIONS)])

    write_csv(os.path.join(out_dir, "dim_cashier.csv"),
              ["id", "code", "name", "store_id", "position_id", "hired_date", "is_active"],
              [[c["id"], c["code"], c["name"], c["store_id"], pos_index[c["position_code"]],
                c["hired_date"].isoformat(),
                "false" if c["fired_date"] else "true"] for c in crew])

    write_csv(os.path.join(out_dir, "dim_category.csv"),
              ["id", "code", "name", "parent_id"],
              [[idx, code, name, ""] for code, (name, idx) in sorted(categories.items(), key=lambda kv: kv[1][1])])

    write_csv(os.path.join(out_dir, "dim_product.csv"),
              ["id", "sku", "name", "category_id", "unit", "list_price"],
              [[p["id"], p["sku"], p["name"], p["category_id"], "шт", p["price"]]
               for p in products])

    write_csv(os.path.join(out_dir, "dim_date.csv"),
              ["date", "year", "quarter", "month", "week", "dow", "is_weekend", "is_holiday"],
              dim_date_rows)

    write_csv(os.path.join(out_dir, "dim_time.csv"),
              ["hour", "part_of_day"],
              [[h, PART_OF_DAY[h]] for h in range(24)])

    # --- пишем факты ---
    write_csv(os.path.join(out_dir, "sales.csv"),
              ["id", "sale_no", "ts", "date_id", "hour", "store_id", "cashier_id",
               "order_type", "items_count", "total_amount", "status", "refunded_sale_id"],
              sale_rows)
    write_csv(os.path.join(out_dir, "sale_items.csv"),
              ["id", "sale_id", "line_no", "product_id", "qty", "unit_price", "amount"],
              item_rows)
    write_csv(os.path.join(out_dir, "payments.csv"),
              ["id", "sale_id", "method", "amount"],
              pay_rows)

    if not args.quiet:
        print("Готово. seed=%d, дней=%d" % (args.seed, total_days), file=sys.stderr)
        print("  чеков:    %d" % len(sale_rows), file=sys.stderr)
        print("  позиций:  %d" % len(item_rows), file=sys.stderr)
        print("  платежей: %d" % len(pay_rows), file=sys.stderr)
        print("  каталог:  %s" % out_dir, file=sys.stderr)


if __name__ == "__main__":
    main()
