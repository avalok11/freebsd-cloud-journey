#!/usr/bin/env python3
"""Генератор синтетических данных о продажах сети пекарен «Хлебушек».

Справочники `dim_store`, `dim_cashier` и `dim_product` — **SCD Type 2**: у каждой
сущности есть несколько версий с `valid_from` / `valid_to` / `is_current`, и факты
ссылаются на **id версии, действовавшей на дату факта**. Благодаря этому история
не ломается: приостановка точки на ремонт, повышение кассира, изменение цены
товара — это новые версии, а старые чеки остаются привязанными к своим.

Только стандартная библиотека: генератор должен запускаться на любой машине без
установки зависимостей и без virtualenv.

Имя каждого CSV совпадает с именем таблицы, в которую он грузится
(`fact_sale.csv`, `dim_store.csv` и т.д.) — на этом построен `load-data.sh`:
он ищет файл по имени таблицы.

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
OPEN_END = date(9999, 12, 31)           # «действует по сей день»

YEARS = (2025, 2026)
MONTHS = (3, 4, 5)                     # март-май двух лет

CLUSTERS = [
    ("CL-01", "Центральный", "Москва"),
    ("CL-02", "Северный", "Москва"),
    ("CL-03", "Южный", "Москва"),
]

# (код, название, индекс куста, формат, дата первого открытия)
STORES = [
    ("ST-01", "Хлебушек на Тверской", 0, "street", "2019-03-12"),
    ("ST-02", "Хлебушек на Столешникове", 0, "mall", "2020-09-01"),
    ("ST-03", "Хлебушек на Арбате", 0, "street", "2018-06-20"),
    ("ST-04", "Хлебушек в Чистых прудах", 0, "mini", "2022-02-14"),
    ("ST-05", "Хлебушек на Соколе", 1, "street", "2019-11-05"),
    ("ST-06", "Хлебушек на Соколиной", 1, "mall", "2023-04-18"),
    ("ST-07", "Хлебушек в Медведково", 1, "street", "2021-08-09"),
    ("ST-08", "Хлебушек на Профсоюзной", 2, "mall", "2020-02-24"),
    ("ST-09", "Хлебушек в Ясенево", 2, "mini", "2024-05-30"),
    ("ST-10", "Хлебушек на Мичуринском", 2, "street", "2025-09-08"),
]

ADDRESSES = ["Тверская", "Столешникова", "Арбат", "Чистые пруды", "Сокол",
             "Соколиная", "Мичуринский", "Профсоюзная", "Ясенево", "Чертановская"]

# События точек: код -> [(дата, {изменения})]
STORE_EVENTS = {
    "ST-03": [(date(2026, 4, 6), {"status": "suspended_repair"}),
              (date(2026, 4, 19), {"status": "open"})],
    "ST-06": [(date(2026, 5, 15), {"status": "closed_fine"})],
    "ST-07": [(date(2025, 5, 12), {"status": "suspended_renovation"}),
              (date(2025, 6, 2), {"status": "open"})],
}

POSITIONS = [
    ("trainee", "Стажёр", 1, 220.0),
    ("cashier", "Кассир-бариста", 2, 350.0),
    ("senior", "Старший смены", 3, 480.0),
]

LAST_NAMES = [
    "Белова", "Громов", "Дорофеева", "Ерёмин", "Жукова", "Зимин", "Ильина",
    "Ковалёв", "Лебедева", "Морозов", "Нестерова", "Ольхина", "Панов",
    "Рыбина", "Соколова", "Тихонова", "Усанова", "Фёдорова", "Чернова",
    "Шилова",
]
FIRST_NAMES = [
    "Арина", "Богдан", "Вера", "Глеб", "Дарья", "Егор", "Жанна", "Захар",
    "Ирина", "Кирилл", "Лидия", "Марат", "Нина", "Олег", "Полина", "Роман",
    "Софья", "Тимур", "Ульяна", "Ярослав",
]

STORE_CREW = [("trainee", 1), ("cashier", 2), ("senior", 1)]
SHIFT_PATTERNS = [5, 2]                 # график: смен из семи дней

# События сотрудников
PROMOTION_EVERY = 5                     # каждый 5-й: trainee -> cashier
TRANSFER_EVERY = 7                      # каждый 7-й: перевод в другую точку
FIRE_EVERY = 10                         # каждый 10-й: увольнение
PROMOTION_DATE = date(2026, 3, 1)
TRANSFER_DATE = date(2026, 4, 1)

# События товаров
PRICE_INCREASE_DATE = date(2026, 5, 1)
PRICE_INCREASE_PCT = 0.12
PRODUCT_WITHDRAWN = {"CLD-AMT-075": date(2026, 4, 1)}   # вывод из ассортимента

# Модель спроса
BASE_CHECKS_PER_DAY = 400
DOW_FACTOR = {1: 0.85, 2: 0.88, 3: 0.90, 4: 0.95, 5: 1.15, 6: 1.35, 7: 1.10}
MONTH_FACTOR = {3: 1.00, 4: 0.97, 5: 0.93}
HOLIDAY_FACTOR = {(3, 8): 0.90, (5, 1): 0.80, (5, 9): 0.85}
YEAR_TREND = {2025: 1.00, 2026: 1.08}

HOUR_WEIGHTS = {
    7: 9, 8: 16, 9: 12, 10: 8, 11: 6, 12: 9, 13: 10, 14: 8,
    15: 6, 16: 6, 17: 9, 18: 14, 19: 12, 20: 8, 21: 5,
}

PAY_METHODS = [("card", 0.60), ("sbp", 0.25), ("cash", 0.15)]

P_MAIN = 0.75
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


# --------------------------------------------------------------------------
# Вспомогательное
# --------------------------------------------------------------------------

def is_holiday(d):
    return (d.month, d.day) in HOLIDAY_FACTOR


def iter_days():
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


def make_versions(base, events):
    """Строит цепочку версий: база + отсортированные события.

    Полуинтервал действия: [valid_from, valid_to). Текущая версия — последняя,
    у неё valid_to = 9999-12-31 и is_current = true.
    """
    versions = []
    cur = dict(base)
    for day, changes in sorted(events, key=lambda e: e[0]):
        if day <= cur["valid_from"]:
            continue
        versions.append({**cur, "valid_to": day, "is_current": False})
        cur = {**cur, **changes, "valid_from": day}
    versions.append({**cur, "valid_to": OPEN_END, "is_current": True})
    return versions


def assign_ids(versions):
    for i, v in enumerate(versions, start=1):
        v["id"] = i
    return versions


def version_at(versions, day):
    """Версия, действовавшая на дату (полуинтервал [valid_from, valid_to))."""
    for v in versions:
        if v["valid_from"] <= day < v["valid_to"]:
            return v
    return None


def weighted_choice(rng, options):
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


# --------------------------------------------------------------------------
# Справочники
# --------------------------------------------------------------------------

def build_store_versions():
    """Версии точек: первая — open с даты открытия, дальше события статусов."""
    versions = []
    for idx, (code, name, cl_idx, fmt, opened) in enumerate(STORES):
        base = {
            "code": code,
            "name": name,
            "cluster_id": cl_idx + 1,
            "city": CLUSTERS[cl_idx][2],
            "address": "ул. %s, %d" % (ADDRESSES[idx], 10 + idx * 3),
            "opened_date": date.fromisoformat(opened),
            "format": fmt,
            "status": "open",
            "valid_from": date.fromisoformat(opened),
        }
        versions.extend(make_versions(base, STORE_EVENTS.get(code, [])))
    return assign_ids(versions)


def build_cashiers(rng, store_versions):
    """Сотрудники и их версии: найм, повышение, перевод, увольнение."""
    by_code = {}
    for v in store_versions:
        by_code.setdefault(v["code"], []).append(v)

    crew = []
    n = 0
    for store_idx, (code, _name, _cl, _fmt, _opened) in enumerate(STORES):
        for role, count in STORE_CREW:
            for _ in range(count):
                n += 1
                last = LAST_NAMES[(n * 7 + store_idx) % len(LAST_NAMES)]
                first = FIRST_NAMES[(n * 11 + store_idx * 3) % len(FIRST_NAMES)]
                crew.append({
                    "code": "EMP-%03d" % n,
                    "name": "%s %s" % (last, first),
                    "store_code": code,
                    "position_code": role,
                    "hired_date": date(2023, 1, 10) + timedelta(days=rng.randrange(0, 900)),
                    "fired_date": None,
                    "pattern": SHIFT_PATTERNS[(n + store_idx) % len(SHIFT_PATTERNS)],
                    "offset": (n * 3) % 7,
                    "weight": {"trainee": 0.10, "cashier": 0.45, "senior": 0.45}[role],
                    "promote": role == "trainee" and n % PROMOTION_EVERY == 0,
                    "transfer_to": None,
                })

    # переводы: в следующую по номеру точку, если она открыта на дату перевода
    codes = [s[0] for s in STORES]
    for i, c in enumerate(crew):
        if (i + 1) % TRANSFER_EVERY == 0:
            target = codes[(codes.index(c["store_code"]) + 1) % len(codes)]
            if version_at(by_code[target], TRANSFER_DATE) is not None:
                c["transfer_to"] = target

    # увольнения
    for i, c in enumerate(crew):
        if (i + 1) % FIRE_EVERY == 0:
            c["fired_date"] = date(2026, 4, 1) + timedelta(days=rng.randrange(0, 40))

    pos_index = {code: i + 1 for i, (code, _n, _g, _r) in enumerate(POSITIONS)}

    versions = []
    for c in crew:
        base = {
            "code": c["code"],
            "name": c["name"],
            "store_code": c["store_code"],
            "position_id": pos_index[c["position_code"]],
            "status": "active",
            "valid_from": c["hired_date"],
        }
        events = []
        if c["promote"]:
            events.append((PROMOTION_DATE, {"position_id": pos_index["cashier"]}))
        if c["transfer_to"]:
            events.append((TRANSFER_DATE, {"store_code": c["transfer_to"]}))
        if c["fired_date"]:
            events.append((c["fired_date"], {"status": "fired"}))

        chain = make_versions(base, events)
        # store_id — id версии точки, действовавшей на дату начала версии кассира
        for v in chain:
            sv = version_at(by_code[v["store_code"]], v["valid_from"])
            if sv is None:
                sv = by_code[v["store_code"]][0]
            v["store_id"] = sv["id"]
        versions.extend(chain)

    return crew, assign_ids(versions), by_code


def build_product_versions(products):
    """Версии товаров: базовая цена, повышение цен, вывод из ассортимента."""
    versions = []
    for p in products:
        base = {
            "sku": p["sku"],
            "name": p["name"],
            "category_id": p["category_id"],
            "unit": "шт",
            "list_price": p["price"],
            "status": "active",
            "valid_from": date(2025, 1, 1),
        }
        events = []
        withdrawn = PRODUCT_WITHDRAWN.get(p["sku"])
        if withdrawn:
            events.append((withdrawn, {"status": "inactive"}))
        else:
            new_price = round(p["price"] * (1 + PRICE_INCREASE_PCT))
            events.append((PRICE_INCREASE_DATE, {"list_price": float(new_price)}))
        versions.extend(make_versions(base, events))
    return assign_ids(versions)


# --------------------------------------------------------------------------
# Наполнение чека
# --------------------------------------------------------------------------

def active_products_by_group(product_versions, day, group_keys):
    """Активные на дату версии товаров, сгруппированные для наполнения чека."""
    groups = {}
    for v in product_versions:
        if v["status"] != "active":
            continue
        if not (v["valid_from"] <= day < v["valid_to"]):
            continue
        groups.setdefault(v["category_id"], []).append(v)

    baskets = {}
    for key, cat_ids in group_keys.items():
        baskets[key] = [v for cat in cat_ids for v in groups.get(cat, [])]
    return baskets


def build_basket(rng, baskets):
    """Набор позиций чека по категориям."""
    items = [rng.choice(baskets["bread"])]
    if rng.random() < P_MAIN:
        items.append(rng.choice(baskets["main"]))
    if rng.random() < P_COFFEE:
        items.append(rng.choice(baskets["coffee"]))
    if rng.random() < P_COLD:
        items.append(rng.choice(baskets["cold"]))
    if rng.random() < P_SWEET:
        items.append(rng.choice(baskets["sweet"]))
    if rng.random() < P_PIROZHKI:
        items.append(rng.choice(baskets["pirozhki"]))
    if rng.random() < P_TORT:
        items.append(rng.choice(baskets["tort"]))
    if rng.random() < P_PIE:
        items.append(rng.choice(baskets["pie"]))
    return items


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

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

    # группы категорий для наполнения чека (по id категории)
    cat_ids = {code: idx for code, (_name, idx) in categories.items()}
    group_keys = {
        "bread": [cat_ids["bread"]],
        "main": [cat_ids["sandwiches"], cat_ids["layka"]],
        "coffee": [cat_ids["coffee"]],
        "cold": [cat_ids["cold"]],
        "sweet": [cat_ids["cakes"], cat_ids["pasta"]],
        "pirozhki": [cat_ids["pirozhki"]],
        "tort": [cat_ids["tort"]],
        "pie": [cat_ids["pie"]],
    }

    # --- справочники ---
    store_versions = build_store_versions()
    crew, cashier_versions, store_by_code = build_cashiers(rng, store_versions)
    product_versions = build_product_versions(products)

    cashier_by_code = {}
    for v in cashier_versions:
        cashier_by_code.setdefault(v["code"], []).append(v)

    crew_by_code = {c["code"]: c for c in crew}

    # базовый множитель точки
    store_factor = {code: 0.85 + rng.random() * 0.30 for code, *_ in STORES}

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
    sale_rows, item_rows, pay_rows = [], [], []
    sale_id = item_id = pay_id = sale_no = 0

    for day_index, day in enumerate(days):
        baskets = active_products_by_group(product_versions, day, group_keys)
        missing = [k for k in group_keys if not baskets.get(k)]
        if missing:
            sys.exit("Ошибка: на %s нет активных товаров в группах %s" % (day, missing))

        for code, versions in store_by_code.items():
            sv = version_at(versions, day)
            if sv is None or sv["status"] != "open":
                continue                      # точка закрыта или ещё не открыта

            # сотрудники этой точки: активные на дату и работающие по графику
            working = []
            for c_code, c_versions in cashier_by_code.items():
                cv = version_at(c_versions, day)
                if cv is None or cv["status"] != "active":
                    continue
                if cv["store_code"] != code:
                    continue
                person = crew_by_code[c_code]
                if (day_index + person["offset"]) % 7 >= person["pattern"]:
                    continue
                working.append((cv, person["weight"]))
            if not working:
                continue

            checks = BASE_CHECKS_PER_DAY * args.scale
            checks *= DOW_FACTOR[day.isoweekday()]
            checks *= MONTH_FACTOR[day.month]
            checks *= HOLIDAY_FACTOR.get((day.month, day.day), 1.0)
            checks *= YEAR_TREND[day.year]
            checks *= store_factor[code]
            n_checks = max(1, int(round(checks)))

            for _ in range(n_checks):
                cv = weighted_choice(rng, working)
                hour = weighted_choice(rng, list(HOUR_WEIGHTS.items()))
                ts = datetime(day.year, day.month, day.day, hour,
                              rng.randrange(0, 60), rng.randrange(0, 60))

                basket = build_basket(rng, baskets)
                lines = []
                items_count = 0
                total = 0.0
                for line_no, pv in enumerate(basket, start=1):
                    qty = 2 if rng.random() < P_QTY2 else 1
                    price = pv["list_price"]
                    amount = round(qty * price, 2)
                    items_count += 1
                    total += amount
                    lines.append((line_no, pv["id"], qty, price, amount))

                sale_id += 1
                sale_no += 1
                order_type = "takeaway" if rng.random() < P_TAKEAWAY else "dine_in"
                sale_rows.append([
                    sale_id, "S-%s-%07d" % (code, sale_no), ts.isoformat(sep=" "),
                    day.isoformat(), hour, sv["id"], cv["id"], order_type,
                    items_count, round(total, 2), "closed", "",
                ])
                for line_no, product_id, qty, price, amount in lines:
                    item_id += 1
                    item_rows.append([item_id, sale_id, line_no, product_id, qty, price, amount])

                method = weighted_choice(rng, PAY_METHODS)
                pay_id += 1
                pay_rows.append([pay_id, sale_id, method, round(total, 2)])
                if rng.random() < P_TWO_PAYMENTS:
                    other = weighted_choice(rng, [(m, w) for m, w in PAY_METHODS if m != method])
                    split = round(total * rng.uniform(0.3, 0.7), 2)
                    pay_id += 1
                    pay_rows.append([pay_id, sale_id, other, round(total - split, 2)])

                if rng.random() < P_REFUND:
                    sale_id += 1
                    sale_no += 1
                    ref_total = round(total * rng.uniform(0.5, 1.0), 2)
                    ref_items = max(1, len(lines) - rng.randrange(0, 2))
                    sale_rows.append([
                        sale_id, "R-%s-%07d" % (code, sale_no),
                        ts.isoformat(sep=" "), day.isoformat(), hour,
                        sv["id"], cv["id"], order_type, ref_items, ref_total,
                        "refunded", sale_id - 1,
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

    write_csv(os.path.join(out_dir, "dim_position.csv"),
              ["id", "code", "name", "grade_level", "base_hourly_rate"],
              [[i + 1, code, name, grade, rate]
               for i, (code, name, grade, rate) in enumerate(POSITIONS)])

    write_csv(os.path.join(out_dir, "dim_category.csv"),
              ["id", "code", "name", "parent_id"],
              [[idx, code, name, ""]
               for code, (name, idx) in sorted(categories.items(), key=lambda kv: kv[1][1])])

    write_csv(os.path.join(out_dir, "dim_store.csv"),
              ["id", "code", "name", "cluster_id", "city", "address", "opened_date",
               "format", "status", "valid_from", "valid_to", "is_current"],
              [[v["id"], v["code"], v["name"], v["cluster_id"], v["city"], v["address"],
                v["opened_date"].isoformat(), v["format"], v["status"],
                v["valid_from"].isoformat(), v["valid_to"].isoformat(),
                "true" if v["is_current"] else "false"]
               for v in store_versions])

    write_csv(os.path.join(out_dir, "dim_cashier.csv"),
              ["id", "code", "name", "store_id", "position_id", "status",
               "valid_from", "valid_to", "is_current"],
              [[v["id"], v["code"], v["name"], v["store_id"], v["position_id"],
                v["status"], v["valid_from"].isoformat(), v["valid_to"].isoformat(),
                "true" if v["is_current"] else "false"]
               for v in cashier_versions])

    write_csv(os.path.join(out_dir, "dim_product.csv"),
              ["id", "sku", "name", "category_id", "unit", "list_price", "status",
               "valid_from", "valid_to", "is_current"],
              [[v["id"], v["sku"], v["name"], v["category_id"], v["unit"],
                v["list_price"], v["status"], v["valid_from"].isoformat(),
                v["valid_to"].isoformat(), "true" if v["is_current"] else "false"]
               for v in product_versions])

    write_csv(os.path.join(out_dir, "dim_date.csv"),
              ["date", "year", "quarter", "month", "week", "dow", "is_weekend", "is_holiday"],
              dim_date_rows)

    write_csv(os.path.join(out_dir, "dim_time.csv"),
              ["hour", "part_of_day"],
              [[h, PART_OF_DAY[h]] for h in range(24)])

    # --- пишем факты (имя файла = имя таблицы) ---
    write_csv(os.path.join(out_dir, "fact_sale.csv"),
              ["id", "sale_no", "ts", "date_id", "hour", "store_id", "cashier_id",
               "order_type", "items_count", "total_amount", "status", "refunded_sale_id"],
              sale_rows)
    write_csv(os.path.join(out_dir, "fact_sale_item.csv"),
              ["id", "sale_id", "line_no", "product_id", "qty", "unit_price", "amount"],
              item_rows)
    write_csv(os.path.join(out_dir, "fact_payment.csv"),
              ["id", "sale_id", "method", "amount"],
              pay_rows)

    if not args.quiet:
        print("Готово. seed=%d, дней=%d" % (args.seed, len(days)), file=sys.stderr)
        print("  версий точек:     %d" % len(store_versions), file=sys.stderr)
        print("  версий кассиров:  %d" % len(cashier_versions), file=sys.stderr)
        print("  версий товаров:   %d" % len(product_versions), file=sys.stderr)
        print("  чеков:    %d" % len(sale_rows), file=sys.stderr)
        print("  позиций:  %d" % len(item_rows), file=sys.stderr)
        print("  платежей: %d" % len(pay_rows), file=sys.stderr)
        print("  каталог:  %s" % out_dir, file=sys.stderr)


if __name__ == "__main__":
    main()
