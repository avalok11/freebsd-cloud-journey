# День 8 — Отчёты в Metabase: настройка, подключение, сборка дашборда

**Дата:** 2026-12-10 · **Статус:** выполнен, отчётов четыре из девяти, остальные отложены.

Практическая часть Дня 8. Схема данных, витрины и генератор описаны в
[`06-analytics-postgresql-plan.md`](./06-analytics-postgresql-plan.md) (разделы 2–3), архитектура
jail'ов и доступ снаружи — там же, раздел 1. Здесь только BI: как подключить
Metabase к базе «Хлебушек» и собрать отчёты.

## Контекст

| Что | Проверка |
|---|---|
| База `hlebushki` создана, схема применена | `sudo bastille cmd pg psql -U postgres -d hlebushki -c '\dt'` — 11 таблиц |
| Данные загружены | `sudo bastille cmd pg psql -U postgres -d hlebushki -c 'select count(*) from fact_sale'` |
| Витрины и представления собраны | `\dm` — 6 витрин, `\dv` — 4 представления |
| jail `metabase` запущен | `sudo bastille cmd metabase service metabase status` |
| Доступ по HTTPS с Мака | `/usr/bin/curl -I https://hlebushki.lab.sel` — см. примечание ниже |

> **Про `curl`.** В окружении conda/Homebrew на Маке может оказаться не системный
> `curl`, а собранный с OpenSSL: он не смотрит macOS Keychain и на наш
> самоподписанный корень отвечает `SSL certificate problem: self-signed
> certificate in certificate chain`, хотя браузер страницу открывает нормально.
> Проверять надо системным — `/usr/bin/curl`.

Метабаза самого Metabase (пользователи, вопросы, дашборды) лежит **в нашей БД**
`metabase`, а не во встроенной H2 — см.
[`templates/metabase/metabase.conf`](./templates/metabase/metabase.conf).
Поэтому снапшот jail'а `pg` — это и снапшот дашбордов.

## Шаги

### 1. Базовая настройка Metabase

1. Открыть `https://hlebushki.lab.sel`. Сертификат выпущен нашим TLS-CA, корень
   добавлен в Keychain на Маке (раздел 1.8 плана).
2. Пройти первичную настройку: локальный администратор (email + пароль), язык
   интерфейса, остальные шаги пропустить.
3. На шаге «Add your data» базу **не подключать** — сначала создать роль для
   чтения (п. 2).

Пароль администратора Metabase — секрет, в репозиторий не попадает.

### 2. Роль для чтения аналитической БД

Metabase подключается к `hlebushki` отдельной ролью **только на чтение** — не под
`postgres` и не под `metabase` (это владелец служебной базы метабазы).

Роль, базу и права создаёт шаблон
[`templates/pg/Bastillefile`](./templates/pg/Bastillefile) — при применении
передаются оба пароля:

```sh
sudo bastille template pg /usr/local/bastille/templates/pg \
  --arg PG_PASSWORD='<пароль metabase>' \
  --arg RO_PASSWORD="$(cat /root/.pg-secrets/ro_pass)"
```

Шаблон создаёт `metabase_ro`, базу `hlebushki`, выдаёт `CONNECT`, `USAGE` и
`SELECT ON ALL TABLES` и добавляет правило `pg_hba.conf`. `ALL TABLES` в
PostgreSQL включает и материализованные витрины, и представления. Пароли —
секреты, в репозиторий не попадают.

> **Шаблон не идемпотентен по `CREATE ROLE` и `CREATE DATABASE`:** если роль или
> база уже есть, повторное применение на этом шаге упадёт. Правило `pg_hba.conf`
> при этом проверяется через `grep -q` и не дублируется. Схему БД применяем
> отдельно: `psql -U postgres -d hlebushki -f schema.sql`.

Проверка, что роль есть:

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "\du metabase_ro"
```

Ручной вариант, если шаблон не переприменяется:

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki <<'SQL'
CREATE ROLE metabase_ro LOGIN PASSWORD '<пароль>';
GRANT CONNECT ON DATABASE hlebushki TO metabase_ro;
GRANT USAGE ON SCHEMA public TO metabase_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO metabase_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO metabase_ro;
SQL
```

#### 2.1. Правило в `pg_hba.conf` — без него подключения не будет

Изначально из подсети jail'ов была разрешена **только** пара «база `metabase` +
пользователь `metabase»`:

```
 host  |   database    | user_name  |  address   |  auth_method
-------+---------------+------------+------------+---------------
 host  | {metabase}    | {metabase} | 10.10.10.0 | scram-sha-256
```

Строку для `hlebushki` и `metabase_ro` добавляет шаблон `pg` — идемпотентно:
перед добавлением выполняется `grep -q`, поэтому повторное применение шаблона
строку не дублирует. Правило дописывается в конец файла; в `pg_hba` выигрывает
первое совпавшее, так что порядок здесь не мешает.

Проверка, что строка есть и без ошибок:

```sh
sudo bastille cmd pg psql -U postgres -c "select type, database, user_name, address, auth_method, error from pg_hba_file_rules where database = '{hlebushki}'"
```

Ожидание: `host | {hlebushki} | {metabase_ro} | 10.10.10.0 | scram-sha-256`,
`error` пустой.

Ручной вариант, если шаблон не переприменяется:

```sh
# 1. узнать путь к файлу
sudo bastille cmd pg psql -U postgres -tAc "show hba_file"

# 2. дописать строку (путь берётся из шага 1)
sudo bastille cmd pg sh -c 'HBA=$(psql -U postgres -tAc "show hba_file" | tr -d "[:space:]"); printf "host    hlebushki    metabase_ro    10.10.10.0/24    scram-sha-256\n" >> "$HBA"'

# 3. перечитать конфигурацию
sudo bastille cmd pg psql -U postgres -c "select pg_reload_conf()"
```

Проверка, что роль видит данные и не может их менять:

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "\du metabase_ro"

# подключение по TCP на адрес jail'а — тем же правилом pg_hba, что и Metabase
sudo bastille cmd pg psql "postgresql://metabase_ro:<пароль>@10.10.10.20:5432/hlebushki" -c "select count(*) from mv_sales_daily"
```

Если в jail'е `metabase` нет клиента `psql`, проверять оттуда не нужно: правило
`pg_hba` то же самое, а сам Metabase станет проверкой.

### 3. Подключение к БД «Хлебушек»

Settings → Admin settings → Databases → **Add database** → PostgreSQL
(в русском интерфейсе: «Настройки» → «Настройки администратора» → «Базы
данных» → «Добавить базу данных»).

| Поле | Значение |
|---|---|
| Display name | Хлебушек |
| Host | `10.10.10.20` |
| Port | `5432` |
| Database name | `hlebushki` |
| Username | `metabase_ro` |
| Password | пароль из п. 2 |
| Use an encrypted connection | выключено — трафик идёт по L2 внутри моста `bridge0`, наружу не выходит |

После Save Metabase сканирует схему. Проверка: в Browse data появились
`mv_sales_daily`, `mv_sales_period`, `mv_basket`, `mv_basket_mix`,
`mv_product_popularity`, `mv_cashier_rating` и `v_yoy_day`, `v_yoy_dow`,
`v_yoy_week`, `v_yoy_month`.

### 4. Девять вопросов

| № | Отчёт | Источник | Визуализация | Фильтры |
|---|---|---|---|---|
| 1 | Продажи по кустам, 2025 vs 2026 | `mv_sales_period` при `period_type = 'month'` | столбчатая, серии по `year` | куст, период |
| 2 | Структура ассортимента | `fact_sale_item` + `dim_product` + `dim_category` + `fact_sale` | круговая по категориям | куст, период |
| 3 | Наполненность чека | `mv_basket` | таблица + столбчатая | куст, период |
| 4 | Состав чека по категориям | `mv_basket_mix` + `dim_category` + `fact_sale` | столбчатая | куст, период |
| 5 | Способы оплаты | `fact_payment` + `fact_sale` | столбчатая с долями, серии по годам | куст, период |
| 6 | Топ позиций по выручке | `fact_sale_item` + `dim_product` | таблица с сортировкой | куст, период |
| 7 | Сравнение год-к-году | `v_yoy_day` / `v_yoy_dow` / `v_yoy_week` / `v_yoy_month` | линейная, столбец `revenue_delta_pct` | куст, период |
| 8 | Популярный продукт по слотам | `mv_product_popularity` | тепловая карта или таблица | куст |
| 9 | Рейтинг кассиров | `mv_cashier_rating` | таблица | период |

Подробности по тем, где есть подвох:

- **№ 1 и 7 — без подзапросов.** Дельта год-к-году уже посчитана в витрине
  (`revenue_prev`, `revenue_delta`, `revenue_delta_pct`, `checks_prev`,
  `checks_delta_pct`), в Metabase это готовые столбцы.
- **№ 2, 5, 6 — нужен join.** В конструкторе это несколько таблиц со связями;
  проще и надёжнее написать Native query. Пример для № 5:

  ```sql
  SELECT dt.year,
         p.method,
         sum(p.amount) AS amount,
         round(sum(p.amount) * 100.0 / sum(sum(p.amount)) OVER (PARTITION BY dt.year), 1) AS share_pct
  FROM fact_payment p
  JOIN fact_sale s ON s.id = p.sale_id
  JOIN dim_date dt ON dt.date = s.date_id
  WHERE s.status = 'closed'
  GROUP BY 1, 2
  ORDER BY 1, 3 DESC;
  ```

- **№ 4 — витрина без даты и точки.** `mv_basket_mix` хранит только
  `(sale_id, category_id, amount)`, поэтому фильтры «куст» и «период» приходят
  join'ом с `fact_sale` по `sale_id` (`store_id`, `date_id`). `category_id` —
  собственная категория позиции, название берётся из `dim_category`.
- **№ 8 — `slot_share_pct` и `rank_in_slot` нельзя брать как есть.** Окно в
  витрине считается по `(dow, hour)` без разреза по дате и точке, поэтому
  `slot_share_pct` — доля конкретной строки в выручке слота, а `rank_in_slot`
  ранжирует строки по выручке одной строки: в лидеры выходят самые дорогие
  позиции (в понедельник в 7–9 утра — «Пирог с лососем»), и при одинаковой
  выручке ранг 1 получают сразу несколько строк. Для отчёта нужно агрегировать
  по `(dow, hour, product_sku)` и ранжировать уже суммы.
- **№ 9 — сортировать по `rank_network_month`** (или `rank_network_day` за
  конкретный день) и фильтровать по `year`/`month`. Атрибуты сотрудника
  (`position_name`, `cashier_name`) уже взяты на дату чека, а не актуальные.
  `percentile_month` лежит в [0; 1], но считается по строкам (день × кассир), а
  не по кассирам — для отчёта брать `DISTINCT` по кассиру.

### 5. Дашборд

1. Один дашборд «Хлебушек: продажи».
2. Два фильтра: **куст** (значения из `dim_cluster.name`) и **период**
   (дата `d` либо пара `year` + `month`).
3. Каждый фильтр привязывается к каждому вопросу — в Metabase это делается на
   карточке вопроса, иначе фильтр будет «висеть» без эффекта.
4. Раскладка: сверху № 1 и № 7 (общая картина и динамика), в середине № 2–6
   (структура и наполнение чека), внизу № 8 и № 9 (слоты и люди).

### 6. Сверка с прямым SQL

Правило: цифра в Metabase обязана совпасть с прямым SQL. Расхождение — не
«особенность Metabase», а ошибка модели или витрины.

```sql
-- 1. Выручка и число чеков за май 2026: напрямую из фактов
SELECT dt.year, dt.month, sum(s.total_amount) AS revenue, count(*) AS checks
FROM fact_sale s
JOIN dim_date dt ON dt.date = s.date_id
WHERE s.status = 'closed' AND dt.year = 2026 AND dt.month = 5
GROUP BY 1, 2;

-- то же из витрины периодов
SELECT year, period_num AS month, sum(revenue), sum(checks)
FROM mv_sales_period
WHERE period_type = 'month' AND year = 2026 AND period_num = 5
GROUP BY 1, 2;

-- 2. Дельта год-к-году за май 2026: из представления и вручную
SELECT sum(revenue_delta) FROM v_yoy_month WHERE year = 2026 AND month = 5;

SELECT (SELECT sum(total_amount) FROM fact_sale s JOIN dim_date dt ON dt.date = s.date_id
        WHERE s.status = 'closed' AND dt.year = 2026 AND dt.month = 5)
     - (SELECT sum(total_amount) FROM fact_sale s JOIN dim_date dt ON dt.date = s.date_id
        WHERE s.status = 'closed' AND dt.year = 2025 AND dt.month = 5) AS delta_manual;

-- 3. Среднее число позиций в чеке за май 2026: из mv_basket и напрямую
SELECT round(avg(avg_items), 2) FROM mv_basket
WHERE d >= DATE '2026-05-01' AND d < DATE '2026-06-01';

SELECT round(avg(items_count), 2) FROM fact_sale s JOIN dim_date dt ON dt.date = s.date_id
WHERE s.status = 'closed' AND dt.year = 2026 AND dt.month = 5;
```

## Грабли

- **Нет GraalVM** (Metabase на BSD OpenJDK): экспорт дашборда в PDF и письма с
  вложениями не работают. На экране всё работает.
- **AI-функции отключены** в `metabase.conf` (`MB_METABOT_ENABLED=false`,
  `MB_AI_FEATURES_ENABLED=false`): в этой версии нельзя подключить ни облачного,
  ни локального AI-ассистента, поэтому кнопка AI-бота убрана из интерфейса.
- **Витрины не обновляются сами.** После дозагрузки данных нужен
  `REFRESH MATERIALIZED VIEW` — в `load-data.sh` это шаг 3.
- **Metabase стоит за reverse-proxy.** Заголовки `X-Forwarded-Proto` и
  `X-Forwarded-Host` уже прописаны в
  [`templates/web/nginx.conf`](./templates/web/nginx.conf); без них абсолютные
  ссылки и редиректы уводят на `10.10.10.21:3000` в обход nginx.
- **Возвраты в отчётах не видны.** Все витрины фильтруют `status = 'closed'`;
  возвраты остаются только в фактах.

## Артефакты

- Девять вопросов и дашборд в метабазе Metabase (БД `metabase` в jail'е `pg`)
- [`templates/web/nginx.conf`](./templates/web/nginx.conf) — reverse-proxy, через который открывается Metabase
- [`templates/metabase/metabase.conf`](./templates/metabase/metabase.conf) — конфигурация приложения

## Приёмка (тестирование)

Отметки: ✅ — проверено, ⬜ — проверить.

### 8.1. BI

**✅ Доступ по HTTPS (2026-12-05).** Системный
`/usr/bin/curl -I https://hlebushki.lab.sel` отвечает `200 OK`, в ответе
заголовки Metabase (`Set-Cookie: metabase.DEVICE`, HSTS).

**✅ Первичная настройка Metabase.** Администратор создан, язык выбран, шаг
«Add your data» пропущен — база подключается после создания роли (раздел 1).

**✅ Роль `metabase_ro` создана, доступ только на чтение (раздел 2).**

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "\du metabase_ro"
```

**✅ Правило `pg_hba.conf` для `hlebushki` и `metabase_ro` (раздел 2.1).**

```sh
sudo bastille cmd pg psql -U postgres -c "
select type, database, user_name, address, auth_method, error
from pg_hba_file_rules where database = '{hlebushki}';"
```

Ожидание: строка `host | {hlebushki} | {metabase_ro} | 10.10.10.0 | scram-sha-256`
и пустой `error`.

**✅ Подключение к БД.** Settings → Admin settings → Databases → БД «Хлебушек» →
Test connection. В Browse data видны 6 витрин и 4 представления.

**✅ Девять вопросов собраны.** Задача в начальном виде - По таблице и заметкам раздела 4. Сделано - четыре отчета из таблицы, остальные отложены (главная цель потренироваться создавать отчеты - выполнено).

**✅ Дашборд с фильтрами «куст» и «период».** Фильтры привязаны к каждому
вопросу (раздел 5).

**✅ Сверка с прямым SQL.** Три контрольных запроса из раздела 6 сошлись с
дашбордом. Расхождение — ошибка модели или витрины, а не «особенность Metabase».

### 8.2. Стенд

**✅ Jail'ы и шлюз (2026-12-05 / 2026-12-06).** `web` 10.10.10.10, `pg` 10.10.10.20,
`metabase` 10.10.10.21, все `Up`; `web2` удалён как мусор после проверки шаблона;
`defaultrouter="10.10.10.1"` в jail `web`.

**✅ PF (2026-12-05).** NAT для `10.10.10.0/24`, `rdr ... port = https ->
10.10.10.10 port 443`, `pass` на https; правил для 80 в загруженном ruleset нет.

**✅ Связка `metabase → pg` работает без правил PF (2026-12-05).**

**✅ `web → pg` — доступ тоже есть (плоская L2-модель).**

```sh
sudo bastille cmd web nc -z -w 2 10.10.10.20 5432 && echo "web → pg: доступ есть"
```

Ожидание: успех. Изоляции jail→jail в одном мосту не существует — это свойство
стенда, а не дефект; доступ к БД ограничен `pg_hba.conf` и паролем.

**✅ Выход в интернет из `pg` и доступ к Metabase.**
 
```sh
sudo bastille cmd pg fetch -o /dev/null -q https://freebsd.org && echo "pg → интернет: есть"
sudo bastille cmd pg nc -z -w 2 10.10.10.21 3000 && echo "pg → metabase:3000: доступ есть"
```

Ожидание: обе команды успешны — по той же причине, что и `web → pg`.

**✅ Снапшот jail'а `pg` с базой и откат.** Откат делается только на
остановленном jail'е: иначе PostgreSQL продолжит писать в уже откаченный каталог.

```sh
sudo bastille stop pg
sudo bastille zfs pg snapshot before-upgrade
# верная форма: bastille zfs <jail> snapshot <имя>; откат — bastille zfs <jail> rollback <имя>
sudo bastille start pg

# ... изменение, которое нужно откатить ...

sudo bastille stop pg
sudo bastille zfs pg rollback before-upgrade
sudo bastille start pg
sudo bastille cmd pg psql -U postgres -d hlebushki -c "select count(*) from fact_sale"
```

Ожидание: после отката `count(*)` снова 654 612. Всё, что записано после
снапшота, теряется — это и есть смысл отката. Вместе с базой снимается и
метабаза Metabase.

**✅ Генератор воспроизводит набор (`md5`).**

```sh
# на Mac
cd docs/phase-2/scripts
python3 generate-sales.py --out /tmp/gen1 --quiet
python3 generate-sales.py --out /tmp/gen2 --quiet
md5 /tmp/gen1/fact_sale.csv /tmp/gen2/fact_sale.csv

# сверка с тем, что загружено на ноду
md5 /tmp/gen1/fact_sale.csv
ssh fbsd-3-sel 'md5 /tmp/hlebushki-data/fact_sale.csv'
```

Ожидание: все три `md5` совпадают. Файлы на ноде переименовывались вручную, но
содержимое должно совпадать с генератором.

**✅ Ресурсы (2026-12-05).** JVM стартует с `-Xmx3g`, RSS около 1,2 ГБ,
`swapinfo` показывает `Used 0`.

**✅ TLS-сертификаты (2026-12-06).** И корень CA, и серверный сертификат
перевыпущены с `-utf8`: в jail `web` `subject=CN=hlebushki.lab.sel, O=Хлебушек`,
`issuer=CN=Хлебушек Lab TLS CA`. Старый корень заменён в Keychain на Маке.
