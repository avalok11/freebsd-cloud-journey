-- =====================================================================
-- Схема базы данных «Хлебушек» — учебный стенд Фазы 2
--
-- Звёздная модель: справочники (dimensions) вокруг трёх таблиц фактов.
-- Подробный разбор — docs/phase-2/10-analytics-plan.md → раздел 2.
--
-- Порядок выполнения:
--   1. psql -U postgres -d hlebushki -f schema.sql — создать схему, витрины, представления
--   2. load-data.sh                        — загрузить CSV и пересобрать витрины
--
-- ВАЖНО: витрины в этом файле создаются ПУСТЫМИ (в них нет данных), пока
-- не выполнена загрузка. Пересобрать их — REFRESH MATERIALIZED VIEW.
-- =====================================================================

-- ---------------------------------------------------------------------
-- Сначала сносим витрины и представления: они зависят от таблиц
-- ---------------------------------------------------------------------
DROP MATERIALIZED VIEW IF EXISTS mv_cashier_rating CASCADE;
DROP MATERIALIZED VIEW IF EXISTS mv_product_popularity CASCADE;
DROP MATERIALIZED VIEW IF EXISTS mv_basket_mix CASCADE;
DROP MATERIALIZED VIEW IF EXISTS mv_basket CASCADE;
DROP MATERIALIZED VIEW IF EXISTS mv_sales_period CASCADE;
DROP MATERIALIZED VIEW IF EXISTS mv_sales_daily CASCADE;
DROP VIEW IF EXISTS v_yoy_day CASCADE;
DROP VIEW IF EXISTS v_yoy_dow CASCADE;
DROP VIEW IF EXISTS v_yoy_week CASCADE;
DROP VIEW IF EXISTS v_yoy_month CASCADE;

-- ---------------------------------------------------------------------
-- Таблицы: сначала факты, потом справочники (из-за внешних ключей)
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS fact_payment CASCADE;
DROP TABLE IF EXISTS fact_sale_item CASCADE;
DROP TABLE IF EXISTS fact_sale CASCADE;
DROP TABLE IF EXISTS dim_cashier CASCADE;
DROP TABLE IF EXISTS dim_position CASCADE;
DROP TABLE IF EXISTS dim_store CASCADE;
DROP TABLE IF EXISTS dim_cluster CASCADE;
DROP TABLE IF EXISTS dim_product CASCADE;
DROP TABLE IF EXISTS dim_category CASCADE;
DROP TABLE IF EXISTS dim_date CASCADE;
DROP TABLE IF EXISTS dim_time CASCADE;

-- =====================================================================
-- СПРАВОЧНИКИ
-- =====================================================================

-- --- Куст: группа из 3-4 точек в одном районе/ТЦ ---
CREATE TABLE dim_cluster (
    id   serial PRIMARY KEY,
    code text NOT NULL UNIQUE,
    name text NOT NULL,
    city text NOT NULL
);

-- --- Точка (пекарня/кофейня) — SCD Type 2 ---
-- Каждая смена статуса точки — новая версия с новым суррогатным id.
-- Чеки ссылаются на id версии, действовавшей на дату чека, поэтому приостановка
-- на ремонт не ломает историю: старые чеки остаются привязанными к своей версии.
CREATE TABLE dim_store (
    id           serial PRIMARY KEY,             -- суррогатный ключ версии точки
    code         varchar(20)  NOT NULL,          -- бизнес-ключ: неизменный код точки
    name         varchar(150) NOT NULL,
    cluster_id   int  NOT NULL REFERENCES dim_cluster(id) ON DELETE RESTRICT,
    city         varchar(100) NOT NULL,
    address      varchar(255) NOT NULL,
    opened_date  date NOT NULL,                  -- дата самого первого открытия (не меняется)
    format       varchar(50)  NOT NULL,
    status       varchar(30)  NOT NULL DEFAULT 'open'
                 CHECK (status IN (
                     'open',                     -- работает в штатном режиме
                     'suspended_renovation',     -- приостановлена на реновацию
                     'suspended_repair',         -- приостановлена на ремонт
                     'closed_fine',              -- закрыта по предписанию/штрафам
                     'closed_permanent'          -- закрыта окончательно
                 )),
    valid_from   date NOT NULL,
    valid_to     date NOT NULL DEFAULT '9999-12-31',
    is_current   boolean NOT NULL DEFAULT true,

    CONSTRAINT chk_store_dates CHECK (valid_from <= valid_to)
);

-- у одной точки может быть только одна текущая запись
CREATE UNIQUE INDEX uq_dim_store_current ON dim_store (code) WHERE is_current = true;
-- быстрый поиск работающих сейчас точек
CREATE INDEX idx_dim_store_open ON dim_store (cluster_id, code)
    WHERE is_current = true AND status = 'open';

-- --- Должность: справочник ролей ---
CREATE TABLE dim_position (
    id               serial PRIMARY KEY,
    code             text NOT NULL UNIQUE,      -- trainee / cashier / senior
    name             text NOT NULL,
    grade_level      smallint NOT NULL DEFAULT 1,
    base_hourly_rate numeric(10,2)
);

-- --- Сотрудник точки — SCD Type 2 ---
-- Повышение, перевод в другую точку и увольнение — это новые версии.
-- Дата найма отдельным полем не хранится: это valid_from самой первой версии.
CREATE TABLE dim_cashier (
    id           serial PRIMARY KEY,            -- суррогатный ключ версии сотрудника
    code         varchar(20)  NOT NULL,         -- бизнес-ключ: табельный номер
    name         varchar(150) NOT NULL,         -- ФИО на момент действия версии
    store_id     int  NOT NULL REFERENCES dim_store(id) ON DELETE RESTRICT,
    position_id  int  NOT NULL REFERENCES dim_position(id) ON DELETE RESTRICT,
    status       varchar(20)  NOT NULL DEFAULT 'active'
                 CHECK (status IN ('active', 'fired')),
    valid_from   date NOT NULL,
    valid_to     date NOT NULL DEFAULT '9999-12-31',
    is_current   boolean NOT NULL DEFAULT true,

    CONSTRAINT chk_cashier_dates CHECK (valid_from <= valid_to)
);

-- у одного сотрудника может быть только одна текущая запись
CREATE UNIQUE INDEX uq_dim_cashier_current ON dim_cashier (code) WHERE is_current = true;
-- быстрый поиск актуальных работающих кассиров
CREATE INDEX idx_dim_cashier_active ON dim_cashier (store_id, code)
    WHERE is_current = true AND status = 'active';

-- --- Категория товара (иерархия через parent_id) ---
CREATE TABLE dim_category (
    id        serial PRIMARY KEY,
    code      text NOT NULL UNIQUE,
    name      text NOT NULL,
    parent_id int  REFERENCES dim_category(id) ON DELETE RESTRICT
);

-- --- Товар — SCD Type 2 ---
-- SCD2 решает две задачи сразу:
--   1. история цен: если круассан стоил 205 ₽, а стал 220 ₽, старые чеки
--      ссылаются на версию за 205 ₽ (свой id), новые — на версию за 220 ₽;
--   2. вывод из ассортимента: позиция получает версию со status='inactive',
--      перестаёт попадать в новые чеки, но остаётся в старых отчётах.
CREATE TABLE dim_product (
    id           serial PRIMARY KEY,            -- суррогатный ключ версии товара
    sku          varchar(30)  NOT NULL,         -- бизнес-ключ: неизменный артикул
    name         varchar(150) NOT NULL,
    category_id  int  NOT NULL REFERENCES dim_category(id) ON DELETE RESTRICT,
    unit         varchar(20)  NOT NULL DEFAULT 'шт',
    list_price   numeric(10,2) NOT NULL CHECK (list_price > 0),
    status       varchar(20)  NOT NULL DEFAULT 'active'
                 CHECK (status IN ('active', 'inactive')),
    valid_from   date NOT NULL,
    valid_to     date NOT NULL DEFAULT '9999-12-31',
    is_current   boolean NOT NULL DEFAULT true,

    CONSTRAINT chk_product_dates CHECK (valid_from <= valid_to)
);

-- у одного артикула может быть только одна текущая запись
CREATE UNIQUE INDEX uq_dim_product_current ON dim_product (sku) WHERE is_current = true;
-- быстрый поиск актуальных активных позиций меню (для витрин и генератора)
CREATE INDEX idx_dim_product_active ON dim_product (category_id, sku)
    WHERE is_current = true AND status = 'active';

-- --- Календарь ---
CREATE TABLE dim_date (
    date        date PRIMARY KEY,
    year        smallint NOT NULL,
    quarter     smallint NOT NULL,
    month       smallint NOT NULL,
    week        smallint NOT NULL,   -- ISO-неделя
    dow         smallint NOT NULL,   -- ISO 1=Пн .. 7=Вс
    is_weekend  boolean NOT NULL,
    is_holiday  boolean NOT NULL
);

-- --- Часы суток ---
CREATE TABLE dim_time (
    hour         smallint PRIMARY KEY,
    part_of_day  text NOT NULL
);

-- =====================================================================
-- ФАКТЫ
-- =====================================================================

CREATE TABLE fact_sale (
    id                serial PRIMARY KEY,
    sale_no           text NOT NULL UNIQUE,
    ts                timestamp NOT NULL,
    date_id           date    NOT NULL REFERENCES dim_date(date) ON DELETE RESTRICT,
    hour              smallint NOT NULL REFERENCES dim_time(hour) ON DELETE RESTRICT,
    store_id          int     NOT NULL REFERENCES dim_store(id) ON DELETE RESTRICT,
    cashier_id        int     NOT NULL REFERENCES dim_cashier(id) ON DELETE RESTRICT,
    order_type        text    NOT NULL,   -- takeaway / dine_in
    items_count       smallint NOT NULL,
    total_amount      numeric(12,2) NOT NULL,
    status            text    NOT NULL,   -- closed / refunded
    refunded_sale_id  int     REFERENCES fact_sale(id) ON DELETE RESTRICT
);

CREATE TABLE fact_sale_item (
    id          serial PRIMARY KEY,
    sale_id     int     NOT NULL REFERENCES fact_sale(id) ON DELETE RESTRICT,
    line_no     smallint NOT NULL,
    product_id  int     NOT NULL REFERENCES dim_product(id) ON DELETE RESTRICT,
    qty         numeric(10,2) NOT NULL DEFAULT 1,
    unit_price  numeric(10,2) NOT NULL,
    amount      numeric(12,2) NOT NULL,
    UNIQUE (sale_id, line_no)
);

CREATE TABLE fact_payment (
    id      serial PRIMARY KEY,
    sale_id int     NOT NULL REFERENCES fact_sale(id) ON DELETE RESTRICT,
    method  text    NOT NULL,   -- cash / card / sbp
    amount  numeric(12,2) NOT NULL
);

-- =====================================================================
-- ИНДЕКСЫ под фильтры отчётов
-- =====================================================================
CREATE INDEX idx_sale_date       ON fact_sale (date_id);
CREATE INDEX idx_sale_store_date ON fact_sale (store_id, date_id);
CREATE INDEX idx_sale_cashier    ON fact_sale (cashier_id, date_id);
CREATE INDEX idx_item_sale       ON fact_sale_item (sale_id);
CREATE INDEX idx_item_product    ON fact_sale_item (product_id);
CREATE INDEX idx_pay_sale        ON fact_payment (sale_id);
CREATE INDEX idx_cashier_store   ON dim_cashier (store_id);
CREATE INDEX idx_product_cat     ON dim_product (category_id);
-- поиск версии, действовавшей на дату (point-in-time)
CREATE INDEX idx_store_versions   ON dim_store (code, valid_from, valid_to);
CREATE INDEX idx_cashier_versions ON dim_cashier (code, valid_from, valid_to);
CREATE INDEX idx_product_versions ON dim_product (sku, valid_from, valid_to);

-- =====================================================================
-- ВИТРИНЫ
--
-- SCD2-важно: агрегируем по БИЗНЕС-КЛЮЧУ (store.code, cashier.code,
-- product.sku), а не по суррогатному id версии. Иначе одна и та же точка
-- в разные периоды имела бы разные id версий, и сравнение год-к-году
-- не соединилось бы: у ST-03 версия до ремонта и после — это разные id.
-- =====================================================================

-- --- Продажи по дням ---
CREATE MATERIALIZED VIEW mv_sales_daily AS
SELECT s.date_id::date      AS d,
       st.code              AS store_code,   -- бизнес-ключ точки, не id версии
       st.name              AS store_name,
       st.cluster_id,
       count(DISTINCT s.id) AS checks,
       sum(s.total_amount)  AS revenue,
       sum(s.items_count)   AS items
FROM fact_sale s
JOIN dim_store st ON st.id = s.store_id
WHERE s.status = 'closed'
GROUP BY 1, 2, 3, 4;

-- --- Периоды (день недели / неделя / месяц) с дельтой год-к-году внутри ---
CREATE MATERIALIZED VIEW mv_sales_period AS
WITH per_store AS (
    SELECT 'dow'::text AS period_type, dt.year::int AS year,
           dt.dow::int AS period_num, dt.dow::int AS dow,
           st.cluster_id, st.code AS store_code,
           count(*) AS checks, sum(s.total_amount) AS revenue,
           sum(s.items_count) AS items
    FROM fact_sale s
    JOIN dim_store st ON st.id = s.store_id
    JOIN dim_date dt ON dt.date = s.date_id
    WHERE s.status = 'closed'
    GROUP BY 2, 3, 4, 5, 6

    UNION ALL

    SELECT 'week', dt.year::int, dt.week::int, NULL::int,
           st.cluster_id, st.code,
           count(*), sum(s.total_amount), sum(s.items_count)
    FROM fact_sale s
    JOIN dim_store st ON st.id = s.store_id
    JOIN dim_date dt ON dt.date = s.date_id
    WHERE s.status = 'closed'
    GROUP BY 2, 3, 4, 5, 6

    UNION ALL

    SELECT 'month', dt.year::int, dt.month::int, NULL::int,
           st.cluster_id, st.code,
           count(*), sum(s.total_amount), sum(s.items_count)
    FROM fact_sale s
    JOIN dim_store st ON st.id = s.store_id
    JOIN dim_date dt ON dt.date = s.date_id
    WHERE s.status = 'closed'
    GROUP BY 2, 3, 4, 5, 6
)
SELECT
    c.*,
    p.revenue                        AS revenue_prev,
    p.checks                         AS checks_prev,
    round(c.revenue - p.revenue, 2)   AS revenue_delta,
    round((c.revenue - p.revenue) * 100.0 / NULLIF(p.revenue, 0), 1) AS revenue_delta_pct,
    round((c.checks - p.checks) * 100.0 / NULLIF(p.checks, 0), 1)   AS checks_delta_pct
FROM per_store c
LEFT JOIN per_store p
       ON  p.period_type = c.period_type
       AND p.year        = c.year - 1
       AND p.period_num  = c.period_num
       AND p.store_code  = c.store_code;

-- --- Наполненность чека ---
CREATE MATERIALIZED VIEW mv_basket AS
SELECT s.date_id::date     AS d,
       st.cluster_id,
       st.code             AS store_code,
       count(*)            AS checks,
       avg(s.items_count)  AS avg_items,
       avg(s.total_amount) AS avg_check,
       avg(s.total_amount / s.items_count) AS avg_item_price,
       count(*) FILTER (WHERE s.items_count = 1)  AS one_item_checks,
       count(*) FILTER (WHERE s.items_count >= 4) AS fat_checks
FROM fact_sale s
JOIN dim_store st ON st.id = s.store_id
WHERE s.status = 'closed'
GROUP BY 1, 2, 3;

-- --- Состав чека по категориям ---
-- category_id — СОБСТВЕННАЯ категория позиции (dim_product.category_id), а не
-- dim_category.parent_id: генератор пишет parent_id пустым (иерархии в данных
-- нет), и витрина на parent_id дала бы category_id = NULL во всех строках.
-- Учитываются только закрытые чеки, как и в остальных витринах.
CREATE MATERIALIZED VIEW mv_basket_mix AS
SELECT si.sale_id,
       c.id AS category_id,
       sum(si.amount) AS amount
FROM fact_sale_item si
JOIN fact_sale s    ON s.id = si.sale_id
JOIN dim_product p  ON p.id = si.product_id
JOIN dim_category c ON c.id = p.category_id
WHERE s.status = 'closed'
GROUP BY 1, 2;

-- --- Популярный продукт по слотам (день недели x час) ---
CREATE MATERIALIZED VIEW mv_product_popularity AS
WITH per_product_hour AS (
    SELECT s.date_id::date AS d,
           dt.dow::int      AS dow,
           s.hour::int      AS hour,
           st.cluster_id,
           st.code          AS store_code,
           p.sku            AS product_sku,   -- бизнес-ключ товара, не id версии
           p.name           AS product_name,
           sum(si.qty)          AS qty,
           sum(si.amount)       AS revenue,
           count(DISTINCT s.id) AS checks
    FROM fact_sale_item si
    JOIN fact_sale s ON s.id = si.sale_id
    JOIN dim_store st ON st.id = s.store_id
    JOIN dim_date dt ON dt.date = s.date_id
    JOIN dim_product p ON p.id = si.product_id
    WHERE s.status = 'closed'
    GROUP BY 1, 2, 3, 4, 5, 6, 7
)
SELECT p.*,
       sum(p.revenue) OVER (PARTITION BY p.dow, p.hour) AS slot_revenue,
       round(p.revenue * 100.0
             / NULLIF(sum(p.revenue) OVER (PARTITION BY p.dow, p.hour), 0), 1) AS slot_share_pct,
       dense_rank() OVER (PARTITION BY p.dow, p.hour ORDER BY p.revenue DESC) AS rank_in_slot,
       dense_rank() OVER (PARTITION BY p.hour ORDER BY p.revenue DESC)        AS rank_in_hour
FROM per_product_hour p;

-- --- Рейтинг кассиров на оконных функциях ---
CREATE MATERIALIZED VIEW mv_cashier_rating AS
WITH daily_cashier AS (
    SELECT
        s.date_id::date              AS d,
        dt.week,
        dt.month,
        dt.year,
        st.cluster_id,
        st.code                      AS store_code,
        c.code                       AS cashier_code,
        c.name                       AS cashier_name,   -- из версии на дату чека
        c.position_id                AS position_id,    -- должность на дату чека
        count(DISTINCT s.id)         AS checks_day,
        sum(s.total_amount)          AS rev_day,
        round(avg(s.total_amount), 2) AS avg_check_day,
        round(avg(s.items_count), 2)  AS avg_items_day
    FROM fact_sale s
    JOIN dim_store st ON st.id = s.store_id
    JOIN dim_date dt ON dt.date = s.date_id
    JOIN dim_cashier c ON c.id = s.cashier_id
    WHERE s.status = 'closed'
    GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9
),
period_totals AS (
    SELECT
        dc.*,
        sum(dc.rev_day) OVER (PARTITION BY dc.cashier_code, dc.year, dc.week)  AS rev_week,
        sum(dc.rev_day) OVER (PARTITION BY dc.cashier_code, dc.year, dc.month) AS rev_month,
        count(dc.d) OVER (PARTITION BY dc.cashier_code, dc.year, dc.week)      AS shifts_week,
        count(dc.d) OVER (PARTITION BY dc.cashier_code, dc.year, dc.month)     AS shifts_month,
        sum(dc.rev_day) OVER (PARTITION BY dc.store_code, dc.d)                 AS store_rev_day
    FROM daily_cashier dc
)
SELECT
    pt.d, pt.year, pt.week, pt.month,
    pt.cluster_id, pt.store_code, pt.cashier_code,
    pt.cashier_name,
    pos.name        AS position_name,   -- должность на дату чека, не актуальная
    pos.grade_level AS grade_level,
    pt.checks_day,
    pt.rev_day,
    pt.avg_check_day,
    pt.avg_items_day,
    round(pt.rev_day * 100.0 / NULLIF(pt.store_rev_day, 0), 1) AS store_share_pct,
    pt.rev_week,
    pt.shifts_week,
    round(pt.rev_week / NULLIF(pt.shifts_week, 0), 2)  AS rev_per_shift_week,
    pt.rev_month,
    pt.shifts_month,
    round(pt.rev_month / NULLIF(pt.shifts_month, 0), 2) AS rev_per_shift_month,
    dense_rank() OVER (PARTITION BY pt.d ORDER BY pt.rev_day DESC) AS rank_network_day,
    dense_rank() OVER (PARTITION BY pt.d, pt.cluster_id ORDER BY pt.rev_day DESC) AS rank_cluster_day,
    dense_rank() OVER (PARTITION BY pt.year, pt.week
                        ORDER BY (pt.rev_week / NULLIF(pt.shifts_week, 0)) DESC) AS rank_network_week,
    dense_rank() OVER (PARTITION BY pt.year, pt.month
                        ORDER BY (pt.rev_month / NULLIF(pt.shifts_month, 0)) DESC) AS rank_network_month,
    round((percent_rank() OVER (PARTITION BY pt.year, pt.month ORDER BY pt.rev_month))::numeric, 2)
        AS percentile_month
FROM period_totals pt
LEFT JOIN dim_position pos ON pos.id = pt.position_id;

-- =====================================================================
-- ПРЕДСТАВЛЕНИЯ под сравнения год-к-году
-- =====================================================================

-- --- 1. Календарный день к календарному дню прошлого года ---
CREATE VIEW v_yoy_day AS
SELECT c.d AS d,
       c.store_code, c.store_name, c.cluster_id,
       c.checks, c.revenue, c.items,
       p.checks AS checks_prev, p.revenue AS revenue_prev,
       round(c.revenue - p.revenue, 2) AS revenue_delta,
       round((c.revenue - p.revenue) * 100.0 / NULLIF(p.revenue, 0), 1) AS revenue_delta_pct
FROM mv_sales_daily c
LEFT JOIN mv_sales_daily p
       ON p.d = (c.d - interval '1 year')::date
      AND p.store_code = c.store_code;

-- --- 2. День недели к дню недели прошлого года ---
CREATE VIEW v_yoy_dow AS
SELECT c.year, c.dow, c.store_code, c.cluster_id,
       c.checks, c.revenue, c.items,
       p.checks AS checks_prev, p.revenue AS revenue_prev,
       round((c.revenue - p.revenue) * 100.0 / NULLIF(p.revenue, 0), 1) AS revenue_delta_pct
FROM mv_sales_period c
LEFT JOIN mv_sales_period p
       ON p.period_type = 'dow' AND p.year = c.year - 1
      AND p.dow = c.dow AND p.store_code = c.store_code
WHERE c.period_type = 'dow';

-- --- 3. Неделя к неделе прошлого года ---
CREATE VIEW v_yoy_week AS
SELECT c.year, c.period_num AS week, c.store_code, c.cluster_id,
       c.checks, c.revenue, c.items,
       p.checks AS checks_prev, p.revenue AS revenue_prev,
       round((c.revenue - p.revenue) * 100.0 / NULLIF(p.revenue, 0), 1) AS revenue_delta_pct
FROM mv_sales_period c
LEFT JOIN mv_sales_period p
       ON p.period_type = 'week' AND p.year = c.year - 1
      AND p.period_num = c.period_num AND p.store_code = c.store_code
WHERE c.period_type = 'week';

-- --- 4. Месяц к месяцу прошлого года ---
CREATE VIEW v_yoy_month AS
SELECT c.year, c.period_num AS month, c.store_code, c.cluster_id,
       c.checks, c.revenue, c.items,
       p.checks AS checks_prev, p.revenue AS revenue_prev,
       round((c.revenue - p.revenue) * 100.0 / NULLIF(p.revenue, 0), 1) AS revenue_delta_pct
FROM mv_sales_period c
LEFT JOIN mv_sales_period p
       ON p.period_type = 'month' AND p.year = c.year - 1
      AND p.period_num = c.period_num AND p.store_code = c.store_code
WHERE c.period_type = 'month';
