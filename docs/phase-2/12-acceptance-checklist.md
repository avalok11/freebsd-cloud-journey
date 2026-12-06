# Чек-лист приёмки Фазы 2 (Дни 5–7)

Критерии приёмки, отметки о проверке и инструкции ведутся в
[`10-analytics-plan.md`](./10-analytics-plan.md) → раздел 5. Этот файл — тот же
список, развёрнутый по разделам, чтобы с ним было удобно работать на ноде.

Обозначения: ✅ — проверено (дата и факт), ⬜ — проверить.

## 0. Как запускать

Все SQL — от роли `postgres`: `bastille cmd` выполняет команду в jail'е от
root, и без `-U` клиент упадёт на роли `root`.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "SQL"
```

Ожидаемые числа — для генератора с seed `20260301` (значение по умолчанию).

## 1. Схема и загрузка (День 6)

### 1.1. Объекты БД — ✅ 2026-12-05

`\dt` — 11 таблиц, `\dm` — 6 материализованных витрин, `\dv` — 4 представления,
владелец у всех `postgres`.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c '\dt' -c '\dm' -c '\dv'
```

### 1.2. Объёмы фактов — ✅ 2026-12-05

654 612 чеков, 1 895 412 позиций, 738 761 платёж. Это строки данных; в CSV на
строку больше — заголовок.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select count(*) from fact_sale)      as sales,
       (select count(*) from fact_sale_item) as items,
       (select count(*) from fact_payment)   as pays;"
```

### 1.3. Справочники и версии — ✅ 2026-12-05

15 версий точек, 51 версия кассиров, 106 версий товаров, 184 даты, 10 категорий,
3 куста, 3 должности, 24 часа.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select count(*) from dim_store)    as store_versions,
       (select count(*) from dim_cashier)  as cashier_versions,
       (select count(*) from dim_product)  as product_versions,
       (select count(*) from dim_date)     as dates,
       (select count(*) from dim_category) as categories,
       (select count(*) from dim_cluster)  as clusters,
       (select count(*) from dim_position) as positions,
       (select count(*) from dim_time)     as hours;"
```

### 1.4. Sequences сдвинуты после загрузки — ✅ 2026-12-06

В CSV id'ы явные, `load-data.sh` сдвигает последовательности. Если `last_value`
меньше `max(id)`, следующий INSERT без id столкнётся с существующей строкой.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select last_value from fact_sale_id_seq)      as sale_seq,
       (select max(id)     from fact_sale)           as sale_max,
       (select last_value from fact_sale_item_id_seq) as item_seq,
       (select max(id)     from fact_sale_item)      as item_max,
       (select last_value from fact_payment_id_seq)  as pay_seq,
       (select max(id)     from fact_payment)        as pay_max;"
```

Факт (2026-12-06): 654 612 = 654 612, 1 895 412 = 1 895 412, 738 761 = 738 761.

### 1.5. Статусы чеков — ✅ 2026-12-05

`closed` 649 427, `refunded` 5 185, сумма 654 612.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "select status, count(*) from fact_sale group by 1 order by 1;"
```

## 2. SCD Type 2

### 2.1. Одна текущая версия на бизнес-ключ — ✅ 2026-12-05

Дублей текущих записей 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select count(*) from (select code from dim_store   where is_current group by code having count(*) > 1) t) as dup_store,
       (select count(*) from (select code from dim_cashier where is_current group by code having count(*) > 1) t) as dup_cashier,
       (select count(*) from (select sku  from dim_product where is_current group by sku  having count(*) > 1) t) as dup_product;"
```

### 2.2. Чеки внутри действия версий — ✅ 2026-12-05

Полуинтервал `[valid_from, valid_to)`, нарушений 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) as outside from fact_sale s join dim_store st on st.id = s.store_id
 where s.date_id < st.valid_from or s.date_id >= st.valid_to;"
```

### 2.3. Цена позиции равна `list_price` версии — ✅ 2026-12-05

Расхождений 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) as bad_price from fact_sale_item si join dim_product p on p.id = si.product_id
 where si.unit_price <> p.list_price;"
```

### 2.4. Цепочки версий точек — ✅ 2026-12-05

`ST-07` — 3 версии, `ST-03` — 3, `ST-06` — 2, остальные по одной.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select code, count(*) as versions from dim_store group by 1 having count(*) > 1 order by 2 desc, 1;"
```

### 2.5. Точка в статусе не `open` чеков не создаёт — ✅ 2026-12-06

Ремонт `ST-03`, реновация `ST-07`, закрытие `ST-06` с 2026-05-15 — всё это
версии со статусом не `open`, и на них не должно ссылаться ни одного чека.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) as checks_on_non_open from fact_sale s join dim_store st on st.id = s.store_id
 where st.status <> 'open';"
```

Факт (2026-12-06): 0.

### 2.6. Уволенный кассир не работает — ✅ 2026-12-06

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) as checks_by_fired from fact_sale s join dim_cashier c on c.id = s.cashier_id
 where c.status = 'fired';"
```

Факт (2026-12-06): 0.

### 2.7. Выведенная из меню позиция не попадает в чеки — ✅ 2026-12-06

`CLD-AMT-075` выведен с 2026-04-01: позиции могут ссылаться только на активные
версии товара.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) as items_on_inactive from fact_sale_item si join dim_product p on p.id = si.product_id
 where p.status = 'inactive';"
```

Факт (2026-12-06): 0.

## 3. Ссылочная целостность

### 3.1. Факты без справочников — ✅ 2026-12-06

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select count(*) from fact_sale s left join dim_store   st on st.id   = s.store_id   where st.id   is null) as no_store,
       (select count(*) from fact_sale s left join dim_cashier c  on c.id    = s.cashier_id where c.id    is null) as no_cashier,
       (select count(*) from fact_sale s left join dim_date    d  on d.date  = s.date_id    where d.date  is null) as no_date,
       (select count(*) from fact_sale s left join dim_time    t  on t.hour  = s.hour       where t.hour  is null) as no_hour;"
```

Факт (2026-12-06): 0 / 0 / 0 / 0.

### 3.2. Позиции, платежи и возвраты — ✅ 2026-12-06

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select count(*) from fact_sale_item si left join fact_sale   s on s.id = si.sale_id    where s.id is null) as item_no_sale,
       (select count(*) from fact_sale_item si left join dim_product p on p.id = si.product_id where p.id is null) as item_no_product,
       (select count(*) from fact_payment   p  left join fact_sale   s on s.id = p.sale_id     where s.id is null) as pay_no_sale,
       (select count(*) from fact_sale s left join fact_sale r on r.id = s.refunded_sale_id
         where s.refunded_sale_id is not null and r.id is null) as bad_refund;"
```

Факт (2026-12-06): 0 / 0 / 0 / 0.

## 4. Витрины

### 4.1. Все шесть собраны и непустые — ✅ 2026-12-05

`mv_sales_daily` 1 532 строки, `mv_sales_period` 438, `mv_basket` 1 532,
`mv_basket_mix` 1 882 932, `mv_product_popularity` 763 703,
`mv_cashier_rating` 3 058.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select count(*) from mv_sales_daily)        as daily,
       (select count(*) from mv_sales_period)       as period,
       (select count(*) from mv_basket)             as basket,
       (select count(*) from mv_basket_mix)         as mix,
       (select count(*) from mv_product_popularity) as popularity,
       (select count(*) from mv_cashier_rating)     as rating;"
```

### 4.2. `mv_basket_mix`: категория не NULL, возвраты не попадают — ✅ 2026-12-05

Строк с `category_id IS NULL` — 0. Всего 1 882 932 строки — ровно столько пар
`(sale_id, category_id)` получается по чекам со `status = 'closed'`; со старой
версией витрины (`dim_category.parent_id`) строк было бы 654 612, по одной на
чек, и все с NULL.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) filter (where category_id is null) as null_cat, count(*) as total from mv_basket_mix;"
```

### 4.3. Возвраты не попадают в витрины — ✅ 2026-12-06

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select sum(checks) from mv_sales_daily)                  as checks_daily,
       (select sum(checks) from mv_basket)                       as checks_basket,
       (select count(*)     from fact_sale where status='closed') as closed_facts;"
```

Факт (2026-12-06): 649 427 / 649 427 / 649 427.

### 4.4. Сравнение год-к-году сходится с ручным расчётом — ✅ 2026-12-06

Сравнивать надо **суммы**, а не `sum(revenue_delta)`: у точки `ST-10`, которой
в 2025 году ещё не было, `revenue_prev` равен NULL и в сумму дельт не попадает.

```sh
# из представления
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select sum(revenue) as cur, sum(revenue_prev) as prev from v_yoy_month where year = 2026 and month = 5;"

# вручную из фактов
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select sum(total_amount) from fact_sale s join dim_date d on d.date = s.date_id
         where s.status = 'closed' and d.year = 2026 and d.month = 5) as cur_manual,
       (select sum(total_amount) from fact_sale s join dim_date d on d.date = s.date_id
         where s.status = 'closed' and d.year = 2025 and d.month = 5) as prev_manual;"
```

Факт (2026-12-06): `cur` = `cur_manual` = 71 876 178,00; `prev` = `prev_manual` =
50 340 605,00 — до копейки.

Построчная сверка дельты. **В представлениях `v_yoy_*` колонки `revenue_delta`
нет** — только `revenue_delta_pct`; абсолютная дельта лежит в `mv_sales_period`:

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select store_code, revenue, revenue_prev, revenue_delta,
       round(revenue - revenue_prev, 2) as delta_manual
from mv_sales_period
where period_type = 'month' and year = 2026 and period_num = 5
order by store_code;"
```

Ожидание: `revenue_delta` = `delta_manual` у всех точек, кроме `ST-10`. По
`v_yoy_month` дельты в процентах сошлись с ручным расчётом (2026-12-06); у
`ST-10` `revenue_prev`, `revenue_delta_pct` и ручная дельта — NULL.

### 4.5. Рейтинг кассиров не вырожден — ✅ 2026-12-06

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select d, cashier_code, cashier_name, rev_day, rank_network_day
from mv_cashier_rating where d = DATE '2026-05-20' and rank_network_day = 1;

select min(percentile_month) as p_min, max(percentile_month) as p_max,
       min(rev_per_shift_month) as rps_min, max(rev_per_shift_month) as rps_max,
       count(distinct rev_per_shift_month) as distinct_rps
from mv_cashier_rating where year = 2026 and month = 5;"
```

Факт (2026-12-06): лидер дня 2026-05-20 — `EMP-018` Нестерова Лидия,
243 127,00 ₽, `rank_network_day` = 1; `p_min` = 0,00, `p_max` = 0,96;
`distinct_rps` = 39 — выручка за смену различается, рейтинг не вырожден.

**Про `percentile_month`.** Значение лежит в [0; 1], но считается по строкам
витрины (день × кассир), а `rev_month` у сотрудника повторяется в каждой его
дневной строке. Читать его как «место кассира среди кассиров» нельзя — нужен
`DISTINCT` по кассиру или агрегация.

### 4.6. Доля кассира в выручке точки — ✅ 2026-12-06

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select min(store_share_pct) as min_share, max(store_share_pct) as max_share,
       round(avg(store_share_pct), 1) as avg_share,
       round(count(*)::numeric / count(distinct (d, store_code)), 2) as cashiers_per_store_day
from mv_cashier_rating where d = DATE '2026-05-20';"
```

Факт (2026-12-06): минимум 10,2 %, максимум 100,0 % (в точке-день работал один
кассир), среднее 52,9 % при 1,89 кассира на точку в день.

### 4.7. Популярность по слотам — ✅ 2026-12-06

```sh
# сумма выручки строк слота равна slot_revenue — проверка окна
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select dow, hour, round(sum(revenue), 2) as slot_sum, round(max(slot_revenue), 2) as slot_total
from mv_product_popularity group by 1, 2 order by 1, 2 limit 10;"
```

Факт (2026-12-06): `slot_sum` = `slot_total` во всех десяти проверенных слотах.

**Про `rank_in_slot`.** Ранг считается по выручке одной строки
(дата × точка × товар): в лидеры выходят самые дорогие позиции (в понедельник
в 7–9 утра — «Пирог с лососем», 4 928,00 и 7 392,00 ₽ за строку), а при
одинаковой выручке ранг 1 получают сразу несколько строк. Для отчёта витрину
нужно агрегировать по `(dow, hour, product_sku)` и ранжировать суммы.

### 4.8. Распределение чеков по числу позиций — ✅ 2026-12-06

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select items_count, count(*) as checks from fact_sale where status = 'closed'
group by 1 order by 1;"
```

Факт (2026-12-06): 1 — 40 150, 2 — 190 115, 3 — 251 022, 4 — 134 123,
5 — 31 170, 6 — 2 786, 7 — 60, 8 — 1. Чеки на 1–3 позиции — 481 287 из 649 427
(74 %), «толстые» (4+) — 168 140 (26 %).

### 4.9. Доля чеков с тортом: «толстые» против всех — ⬜

Среди чеков на 4+ позиции доля с тортом — 4,9 % (проверено 2026-12-06). Чтобы
сравнить с остальными, нужен базовый показатель по всем чекам:

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select
  round(100.0 * count(*) filter (where has_tort and items_count >= 4)
        / count(*) filter (where items_count >= 4), 1) as tort_share_fat,
  round(100.0 * count(*) filter (where has_tort) / count(*), 1) as tort_share_all
from (select s.id, s.items_count, bool_or(c.code = 'tort') as has_tort
      from fact_sale s
      join fact_sale_item si on si.sale_id = s.id
      join dim_product p     on p.id = si.product_id
      join dim_category c    on c.id = p.category_id
      where s.status = 'closed'
      group by 1, 2) t;"
```

Ожидание: `tort_share_fat` (4,9 %) заметно выше `tort_share_all`. Код категории
«Торты» — `tort`, «Пирожные» — `cakes`.

## 5. BI (День 7)

Вынесено в [`11-metabase-reports.md`](./11-metabase-reports.md) → раздел 8
«Чек-лист Дня 7»: настройка Metabase, роль `metabase_ro` и правило `pg_hba.conf`,
подключение к БД, девять вопросов, дашборд и сверка с прямым SQL.

## 6. Стенд

### 6.1. Jail'ы — ✅ 2026-12-06

`web` 10.10.10.10, `pg` 10.10.10.20, `metabase` 10.10.10.21, все `Up`, Boot
`on`. `web2` удалён как мусор после проверки шаблона.

### 6.2. Шлюз jail'ов — ✅ 2026-12-05

`defaultrouter="10.10.10.1"` в jail `web` — шлюз на мосте, как и задумано.

### 6.3. PF — ✅ 2026-12-05

`nat on vtnet0 inet from 10.10.10.0/24 to any`, `rdr ... port = https ->
10.10.10.10 port 443`, `pass in on vtnet0 ... to 10.10.10.10 port = https`.
Правил для 80 в загруженном ruleset нет.

### 6.4. Связка jail'ов идёт по L2, мимо PF — ✅ 2026-12-05 (metabase → pg), ⬜ (web → pg)

```sh
sudo bastille cmd metabase nc -z -w 2 10.10.10.20 5432 && echo "metabase → pg: доступ есть"
sudo bastille cmd web       nc -z -w 2 10.10.10.20 5432 && echo "web → pg: доступ есть"
```

Ожидание: обе команды успешны. Изоляции jail→jail в одном мосту не существует —
это известное свойство стенда, а не дефект; доступ к БД ограничен `pg_hba.conf`
и паролем.

### 6.5. Выход в интернет из jail'а — ⬜

```sh
sudo bastille cmd pg fetch -o /dev/null -q https://freebsd.org && echo "pg → интернет: есть"
```

### 6.6. Доступ из `pg` к Metabase — ⬜

```sh
sudo bastille cmd pg nc -z -w 2 10.10.10.21 3000 && echo "pg → metabase:3000: доступ есть"
```

Ожидание: успех — по той же причине, что и в 6.4. Формулировка «нет доступа к
Metabase» в старой версии приёмки была неверной.

### 6.7. Снапшот jail'а `pg` с базой и откат — ⬜

Откат снапшота делается только на остановленном jail'е: иначе PostgreSQL
продолжит писать в уже «откаченный» каталог.

```sh
sudo bastille stop pg
sudo bastille snapshot pg before-upgrade
sudo bastille start pg

# ... изменение, которое нужно откатить (например, тестовая строка) ...

sudo bastille stop pg
sudo bastille zfs pg rollback before-upgrade
sudo bastille start pg
sudo bastille cmd pg psql -U postgres -d hlebushki -c "select count(*) from fact_sale"
```

Ожидание: после отката `count(*)` снова 654 612. Всё, что записано после
снапшота, теряется — это и есть смысл отката.

### 6.8. Генератор воспроизводит набор — ⬜

```sh
# на Mac
cd docs/phase-2/scripts
python3 generate-sales.py --out /tmp/gen1 --quiet
python3 generate-sales.py --out /tmp/gen2 --quiet
md5 /tmp/gen1/fact_sale.csv /tmp/gen2/fact_sale.csv

# и сверка с тем, что загружено на ноду
md5 /tmp/gen1/fact_sale.csv
ssh fbsd-3-sel 'md5 /tmp/hlebushki-data/fact_sale.csv'
```

Ожидание: все три `md5` совпадают. Файлы на ноде переименовывались вручную, но
содержимое должно совпадать с генератором.

### 6.9. Ресурсы — ✅ 2026-12-05

JVM стартует с `-Xmx3g`, RSS около 1,2 ГБ; `swapinfo` показывает `Used 0`.

### 6.10. TLS-сертификаты — ✅ 2026-12-06

И корень CA, и серверный сертификат перевыпущены с `-utf8`: в jail `web`
`subject=CN=hlebushki.lab.sel, O=Хлебушек`, `issuer=CN=Хлебушек Lab TLS CA,
O=lab.sel`. Старый корень заменён в Keychain на Маке.

## 7. Итог

Закрыто по выводу команд: 1.1–1.5, 2.1–2.7, 3.1, 3.2, 4.1–4.8, 6.1–6.3, 6.9,
6.10.

Осталось проверить: 4.9 (доля чеков с тортом — нужен базовый показатель по всем
чекам), чек-лист Дня 7 в `11-metabase-reports.md`, 6.4 (вторая половина),
6.5–6.8.
