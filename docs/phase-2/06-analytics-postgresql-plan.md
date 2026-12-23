# День 6 — PostgreSQL: jail, схема БД, генератор и загрузка

**Дата:** 2026-11-29 … 2026-12-06 · **Статус:** выполнен и принят

Поднимаем jail `pg` с PostgreSQL 17, описываем схему «Хлебушек» (SCD Type 2),
генерируем данные и загружаем их. Metabase-часть — в
[`07-analytics-metabase-plan.md`](./07-analytics-metabase-plan.md), отчёты — в
[`08-metabase-reports.md`](./08-metabase-reports.md).

## Контекст

### Почему аналитику можно поставить на Дни 6–7

Зависимости проверены по плану фазы:

| День | Что нужно от предыдущих | Нужно ли это аналитике |
|---|---|---|
| 4 — jail с VNET, PF, NAT | сеть jail'ов `10.10.10.0/24`, правила PF | **да** — это и есть база |
| 5 — Bastillefile | шаблонизация сервисов | **да** — jail'ы `pg` и `metabase` описываются Bastillefile'ами |
| 10 — изоляция, снапшоты, клоны | ≥2 jail'а | нет, но **проверка изоляции после аналитики богаче**: их будет три, и один с точечным исключением |
| 11 — переносимость arm64↔amd64 | — | нет |
| 12 — bhyve | — | нет |
| 13 — бенчмарк | bhyve | нет |
| 14 — финальный шаблон | всё | нет, но шаблон включит и `pg`/`metabase` |

То есть сдвиг ничего не ломает, а даёт два выигрыша:

- **переносимость** теперь проверяет не только nginx, но и связку «PostgreSQL +
  Metabase» — а это куда интереснее: Metabase на arm64 требует `openjdk25` для
  aarch64, PostgreSQL — свой пакет, и оба надо поднять в jail'е на M4;
- **изоляция** проверяется на трёх jail'ах одновременно, и видно, что точечное
  исключение `metabase → pg:5432` не открывает остальные пути.

Нумерация Дней 6–14:

| День | Тема |
|---|---|
| 6 | PostgreSQL: jail `pg`, схема БД, генератор, загрузка |
| 7 | Metabase: jail, связка с БД, reverse-proxy с TLS |
| 8 | Отчёты в Metabase |
| 9 | Локальный LLM-аналитик (идёт вне очереди) |
| 10 | Изоляция, снапшоты и клоны |
| 11 | Переносимость arm64 ↔ amd64 |
| 12 | bhyve с Debian |
| 13 | Бенчмарк jail vs bhyve |
| 14 | Финальный шаблон и автоматизация |

---

### 1. Архитектура#### 1.1. Топология

```
fbsd-3-sel (172.16.0.5, FreeBSD 15.1 amd64, 4 vCPU 2.2–2.4 ГГц, 8 ГБ RAM)
│
├── хост
│   ├── bridge0  10.10.10.1/24        шлюз для jail'ов (День 4)
│   ├── vtnet0   172.16.0.5/16        физический интерфейс, NAT наружу
│   └── PF: nat для 10.10.10.0/24, rdr 443 → web; связка metabase → pg идёт по L2, без правил
│
└── jail'ы (VNET, все в сети 10.10.10.0/24)
    ├── web       10.10.10.10   nginx            (День 4)
    ├── pg        10.10.10.20   PostgreSQL 17    (День 6)
    └── metabase  10.10.10.21   Metabase, :3000  (День 6)

поток: Metabase (10.10.10.21) ──TCP 5432──▶ PostgreSQL (10.10.10.20)   (по L2, мимо PF)
поток: браузер на Mac ──HTTPS :443──▶ nginx в jail'е web ──▶ Metabase :3000
```

**Два jail'а, а не один.** У PostgreSQL и Metabase разные профили требований:
PostgreSQL хочет `allow.sysvipc` (общая память) и ZFS-датасет под `pgdata`,
Metabase — JVM с heap под гигабайт и отдельный каталог данных. Смешивать их в
одном jail'е — значит получить общий аварийный домен: OOM JVM уронит и базу.
Разделение даёт и учебный результат: два изолированных сервиса на одной ноде.#### 1.2. Jail `pg` — PostgreSQL

Jail создаётся **шаблоном** — [`templates/pg/Bastillefile`](./templates/pg/Bastillefile)
(на ноде: `/usr/local/bastille/templates/pg/Bastillefile`):

```sh
sudo bastille create -B --gateway 10.10.10.1 pg 15.1-RELEASE 10.10.10.20/24 bridge0
sudo bastille template pg /usr/local/bastille/templates/pg \
  --arg PG_PASSWORD='<пароль metabase>' \
  --arg RO_PASSWORD="$(cat /root/.pg-secrets/ro_pass)"
```

Что делает шаблон:

- `CONFIG set allow.sysvipc 1` + `RESTART` — PostgreSQL требует общую память
  System V; без этого `initdb` падает с `could not create shared memory segment:
  Function not implemented`;
- ставит `postgresql17-server`, `postgresql17-client`, `postgresql17-contrib`;
- `SYSRC postgresql_enable="YES"`, `initdb`, старт;
- создаёт пользователя и базу для Metabase, расширение `citext`;
- `listen_addresses = '*'` — PostgreSQL слушает на всех адресах jail'а;
- правило в `pg_hba.conf`: `host metabase metabase 10.10.10.0/24 scram-sha-256` —
  доступ разрешён **только** из подсети jail'ов.#### 1.6. Ресурсы: 8 ГБ на всё

Нода апгрейжена 2026-11-28: было 4 ГБ / 2 vCPU, стало **8 ГБ / 4 vCPU
(2,2–2,4 ГГц)**. Фактические лимиты, заданные шаблонами:

| Компонент | Оценка |
|---|---|
| PostgreSQL (shared_buffers 128 МБ, 20 соединений) | ~300–400 МБ RSS |
| Metabase (JVM `-Xmx3g` из `metabase.conf`) | до ~3,5 ГБ RSS |
| jail `metabase`: `LIMITS add memoryuse 4G` | потолок 4 ГБ на весь jail |
| jail `web` + nginx | ~20 МБ |
| ZFS ARC (пул `zroot`, репликация) | до 2 ГБ |
| **bhyve с Debian** (День 12) | 1 ГБ + overhead |

Итого ~7 ГБ из 8 — **впритык, но сходится**. Три настройки обязательны:

- `vfs.zfs.arc_max` ограничить (2 ГБ вместо дефолта): ARC забирает память у
  PostgreSQL, и тот начинает сбрасывать страницы в swap;
- `-Xmx3g` в `metabase.conf` — дефолт JVM взял бы четверть RAM хоста;
- `LIMITS add memoryuse 4G` — «мягкая» стена для jail'а: при превышении JVM
  получит OOM раньше, чем хост уйдёт в swap. Жёсткий `rctl`-лимит памяти
  ставить нельзя: JVM убьётся сам по `OutOfMemoryError`.

Проверка после запуска:

```sh
sudo swapinfo -s
sudo bastille cmd metabase ps aux | head -3
```#### 1.7. Секреты не хранятся в репозитории

Пароль пользователя PostgreSQL и пароль подключения Metabase — секреты.
В репозитории шаблоны лежат **с плейсхолдерами**:

- `templates/pg/Bastillefile` — `ARG PG_PASSWORD` (служебная база Metabase) и
  `ARG RO_PASSWORD` (роль `metabase_ro` для `hlebushki`); значения передаются
  при применении через `--arg`;
- `templates/metabase/Bastillefile` — `ARG MB_DB_PASS`;
- `templates/metabase/metabase.conf` — `MB_DB_PASS=CHANGE_ME`.

На ноде настоящие значения — в файлах шаблонов, и это единственное место, где
они лежат. В репозиторий (публичный) секреты не попадают никогда.

Metabase-часть архитектуры (jail `metabase`, доступ, связь jail'ов, reverse-proxy
с TLS) — в [`07-analytics-metabase-plan.md`](./07-analytics-metabase-plan.md).

## Шаги

### 2. Структура данных

Схема построена как **звезда**: справочники (dimensions) вокруг трёх таблиц фактов
(facts). Измерения отвечают на вопрос «что», факты — «сколько и когда».

#### 2.1. Меню

Меню взято с публичного меню сети пекарен (2ГИС / Zoon, ноябрь 2026): реальная
структура категорий и реальные ценовые уровни. В «Хлебушек» перенесена
**структура и ценовой уровень**, бренд — свой.

| Категория | Позиций | Примеры и цены (₽) |
|---|---|---|
| **Хлеб** | 7 | Фокачча 121, Бородинский 128, Ржаной 122, Пульезе 144, Хоккайдо 164, Тартин 192, Кантри 222 |
| **Слойка** | 10 | Фисташковая косичка 126, Курник 168, Кленовый пекан 181, Розан с творогом и персиком 193 |
| **Пирожки** | 2 | Пирожок с капустой 78, Пирожок с яблоком 78 |
| **Сэндвичи** | 8 | Круассан классический 94, Сосиска с сыром в слоеном тесте 149, Круассан с ветчиной 205, Мини пицца, Фокачча с курицей 250, Круассан с цыплёнком 309, Круассан с красной рыбой 319 |
| **Пирожные** | 4 | Булочка заварная со сливками 106, Кейк-Попс 114, Молочный ломтик 220, Сникерс 220 |
| **Макароны** | 2 | Макарон фисташковый 79, Макарон шоколадный |
| **Кофе** | 6 | Эспрессо 119, Американо 139–169, Капучино 179, Латте 219, Бурундучино 219, Раф 229 |
| **Холодные напитки** | 6 | Айс американо 189, Айс латте 209, Матча 179, Пчёлка 239, Эспрессо-тоник, Айс матча |
| **Торты** | 4 | Наполеон 656, Сметанник 1096, Морковный 1128, Красный Бархат 1424 |
| **Пироги** | 4 | С лимоном 592, С беконом и картофелем 792, С вишней и клюквой 1304, С лососем 2464 |

Итого **~53 позиции**. Цены фиксированы по меню (без скидок), средний чек
сложится в диапазоне 350–700 ₽ — как в реальной сети.

#### 2.2. Справочники: ключи и связи

##### Принципы

1. **Суррогатный ключ версии + бизнес-ключ сущности.** У каждой сущности есть
   целочисленный `id` (PK) и человекочитаемый `code`/`sku`. Связи в фактах идут
   по `id`, и это **id конкретной версии**.
2. **SCD Type 2 на трёх справочниках.** `dim_store`, `dim_cashier` и
   `dim_product` хранят **историю версий**: у каждой версии `valid_from`,
   `valid_to`, `is_current` и `status`. Факт ссылается на **id версии,
   действовавшей на дату факта** — поэтому смена статуса точки, повышение
   кассира или изменение цены товара не ломают историю: старые чеки остаются
   привязанными к своей версии.
3. **Справочник не удаляют — его деактивируют.** Отсюда `status` вместо
   удаления строки и FK с `ON DELETE RESTRICT`. Закрытая точка, уволенный
   кассир и выведенная из меню позиция остаются в базе со своей версией.
4. **Календарь — справочник, а не вычисление в запросах.** `dim_date` хранит
   готовые `year`, `quarter`, `month`, `week`, `dow`, признаки выходного и
   праздника.
5. **Время — отдельный справочник суток.** `dim_time` с PK `hour` (0–23) и
   признаком части суток — по нему считается «популярный продукт по часам».
6. **Иерархия категорий — самоссылка.** `dim_category.parent_id` → сама на себя.
   В текущих данных иерархии нет: генератор пишет `parent_id` пустым, все
   10 категорий — корневые. Колонка оставлена под будущую иерархию; витрины и
   отчёты используют **собственную категорию позиции** (`dim_product.category_id`).
7. **Витрины агрегируют по бизнес-ключу, а не по id версии.** Это следствие
   SCD2: у одной точки в разные периоды разные id версий (до ремонта и после),
   и сравнение год-к-году по `store_id` просто не соединилось бы. Поэтому в
   витринах `store_code`, `cashier_code`, `product_sku`.

##### Статусы

| Справочник | Значения `status` |
|---|---|
| `dim_store` | `open`, `suspended_renovation`, `suspended_repair`, `closed_fine`, `closed_permanent` |
| `dim_cashier` | `active`, `fired` |
| `dim_product` | `active`, `inactive` |

Период действия версии — полуинтервал `[valid_from, valid_to)`. Текущая версия
имеет `valid_to = '9999-12-31'` и `is_current = true`.

##### Справочники

| Таблица | PK | FK | Бизнес-ключ | SCD | Комментарий |
|---|---|---|---|---|---|
| `dim_cluster` | `id serial` | — | `code` | нет | **куст** — группа из 3–4 точек в одном районе/ТЦ |
| `dim_store` | `id serial` | `cluster_id → dim_cluster(id)` | `code` | **SCD2** | 10 точек: 4 + 3 + 3 по кустам; версии по сменам статуса |
| `dim_position` | `id serial` | — | `code` | нет | **справочник ролей**: trainee / cashier / senior |
| `dim_cashier` | `id serial` | `store_id → dim_store(id)`, `position_id → dim_position(id)` | `code` | **SCD2** | вымышленные сотрудники: версии по найму, повышению, переводу, увольнению |
| `dim_category` | `id serial` | `parent_id → dim_category(id)` | `code` | нет | 10 категорий из меню; `parent_id` пока пуст — иерархии в данных нет |
| `dim_product` | `id serial` | `category_id → dim_category(id)` | `sku` | **SCD2** | ~53 SKU; версии по изменению цены и выводу из ассортимента |
| `dim_date` | `date date` | — | — | нет | календарь |
| `dim_time` | `hour smallint` | — | — | нет | 0–23 и `part_of_day` |

```sql
CREATE TABLE dim_position (
    id               serial PRIMARY KEY,
    code             text NOT NULL UNIQUE,      -- trainee / cashier / senior
    name             text NOT NULL,
    grade_level      smallint NOT NULL DEFAULT 1,
    base_hourly_rate numeric(10,2)              -- ставка за час, ₽
);

CREATE TABLE dim_cashier (
    id          serial PRIMARY KEY,             -- суррогатный ключ ВЕРСИИ
    code        varchar(20)  NOT NULL,          -- табельный номер (не меняется)
    name        varchar(150) NOT NULL,          -- ФИО на момент действия версии
    store_id    int  NOT NULL REFERENCES dim_store(id),
    position_id int  NOT NULL REFERENCES dim_position(id),
    status      varchar(20)  NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'fired')),
    valid_from  date NOT NULL,
    valid_to    date NOT NULL DEFAULT '9999-12-31',
    is_current  boolean NOT NULL DEFAULT true,
    CONSTRAINT chk_cashier_dates CHECK (valid_from <= valid_to)
);

-- у одного сотрудника может быть только одна текущая запись
CREATE UNIQUE INDEX uq_dim_cashier_current
    ON dim_cashier (code) WHERE is_current = true;
```

**Дата найма отдельным полем не хранится** — это `valid_from` самой первой
версии сотрудника. Так у новичка видно стаж: у человека, работающего третий
месяц, выручка за смену не сравнима с опытным сотрудником. `base_hourly_rate` у
должности — точка опоры для отчёта «выручка на час ставки», если понадобится.

Полные DDL всех трёх SCD2-справочников с частичными индексами —
в [`scripts/schema.sql`](./scripts/schema.sql).

##### ER-диаграмма

```mermaid
erDiagram
    dim_cluster {
        int  id PK
        text code UK
        text name
        text city
    }
    dim_store {
        int  id PK
        text code
        text name
        int  cluster_id FK
        text city
        text address
        date opened_date
        text format
        text status
        date valid_from
        date valid_to
        bool is_current
    }
    dim_position {
        int     id PK
        text    code UK
        text    name
        smallint grade_level
        numeric base_hourly_rate
    }
    dim_cashier {
        int  id PK
        text code
        text name
        int  store_id FK
        int  position_id FK
        text status
        date valid_from
        date valid_to
        bool is_current
    }
    dim_category {
        int  id PK
        text code UK
        text name
        int  parent_id FK
    }
    dim_product {
        int     id PK
        text    sku
        text    name
        int     category_id FK
        text    unit
        numeric list_price
        text    status
        date    valid_from
        date    valid_to
        bool    is_current
    }
    dim_date {
        date date PK
        int  year
        int  quarter
        int  month
        int  week
        int  dow
        bool is_weekend
        bool is_holiday
    }
    dim_time {
        smallint hour PK
        text     part_of_day
    }
    fact_sale {
        int      id PK
        text     sale_no UK
        timestamp ts
        date     date_id FK
        smallint hour FK
        int      store_id FK
        int      cashier_id FK
        text     order_type
        int      items_count
        numeric  total_amount
        text     status
        int      refunded_sale_id FK
    }
    fact_sale_item {
        int     id PK
        int     sale_id FK
        int     line_no
        int     product_id FK
        numeric qty
        numeric unit_price
        numeric amount
    }
    fact_payment {
        int     id PK
        int     sale_id FK
        text    method
        numeric amount
    }

    dim_cluster  ||--o{ dim_store   : "куст объединяет точки"
    dim_store    ||--o{ dim_cashier : "сотрудники точки"
    dim_position ||--o{ dim_cashier : "должность"
    dim_category ||--o{ dim_category : "иерархия категорий"
    dim_category ||--o{ dim_product  : "товар в категории"
    dim_store    ||--o{ fact_sale    : "продажи в точке"
    dim_cashier  ||--o{ fact_sale    : "кассир обслужил чек"
    dim_date     ||--o{ fact_sale    : "дата чека"
    dim_time     ||--o{ fact_sale    : "час чека"
    fact_sale    ||--o{ fact_sale_item : "позиции чека"
    dim_product  ||--o{ fact_sale_item : "товар в позиции"
    fact_sale    ||--o{ fact_payment   : "оплаты чека"
```

##### Факты: ключи

| Таблица | PK | FK | UNIQUE | Комментарий |
|---|---|---|---|---|
| `fact_sale` | `id serial` | `store_id`, `cashier_id`, `date_id`, `hour`, `refunded_sale_id` (self) | `sale_no` | `ts` — точное время; `date_id`/`hour` — для joins со справочниками |
| `fact_sale_item` | `id serial` | `sale_id`, `product_id` | `(sale_id, line_no)` | `line_no` — номер позиции в чеке, один товар может идти двумя строками |
| `fact_payment` | `id serial` | `sale_id` | — | один чек может оплачен несколькими способами |

> **Почему `date_id` и `hour` хранятся рядом с `ts`.** Чтобы FK работали и чтобы
> витрины не пересчитали календарь: `ts::date` — выражение, на которое FK не
> повесить. Дублирование `ts` дёшево, а `date_id`/`hour` дают честные ссылки и
> ускоряют группировки.

##### Ссылочная целостность и индексы

```sql
-- справочники не удаляем, а деактивируем
ALTER TABLE dim_store   ADD CONSTRAINT fk_store_cluster   FOREIGN KEY (cluster_id)  REFERENCES dim_cluster(id)  ON DELETE RESTRICT;
ALTER TABLE dim_cashier ADD CONSTRAINT fk_cashier_store    FOREIGN KEY (store_id)    REFERENCES dim_store(id)    ON DELETE RESTRICT;
ALTER TABLE dim_cashier ADD CONSTRAINT fk_cashier_position FOREIGN KEY (position_id) REFERENCES dim_position(id) ON DELETE RESTRICT;

-- SCD2: у одной сущности может быть только одна текущая версия
CREATE UNIQUE INDEX uq_dim_store_current   ON dim_store   (code) WHERE is_current = true;
CREATE UNIQUE INDEX uq_dim_cashier_current ON dim_cashier (code) WHERE is_current = true;
CREATE UNIQUE INDEX uq_dim_product_current ON dim_product (sku)  WHERE is_current = true;

-- поиск версии, действовавшей на дату (point-in-time)
CREATE INDEX idx_store_versions   ON dim_store   (code, valid_from, valid_to);
CREATE INDEX idx_cashier_versions ON dim_cashier (code, valid_from, valid_to);
CREATE INDEX idx_product_versions ON dim_product (sku,  valid_from, valid_to);

-- актуальные активные записи — для витрин и генератора
CREATE INDEX idx_dim_store_open      ON dim_store   (cluster_id, code) WHERE is_current = true AND status = 'open';
CREATE INDEX idx_dim_cashier_active  ON dim_cashier (store_id, code)   WHERE is_current = true AND status = 'active';
CREATE INDEX idx_dim_product_active  ON dim_product (category_id, sku) WHERE is_current = true AND status = 'active';

-- индексы под фильтры отчётов
CREATE INDEX idx_sale_date       ON fact_sale (date_id);
CREATE INDEX idx_sale_store_date ON fact_sale (store_id, date_id);
CREATE INDEX idx_sale_cashier    ON fact_sale (cashier_id, date_id);
CREATE INDEX idx_item_sale       ON fact_sale_item (sale_id);
CREATE INDEX idx_item_product    ON fact_sale_item (product_id);
CREATE INDEX idx_pay_sale        ON fact_payment (sale_id);
```

#### 2.3. Факты

| Таблица | Ключевые поля |
|---|---|
| `fact_sale` | id, sale_no, ts, date_id, hour, store_id, cashier_id, order_type, items_count, total_amount, status, refunded_sale_id |
| `fact_sale_item` | id, sale_id, line_no, product_id, qty, unit_price, amount |
| `fact_payment` | id, sale_id, method, amount |

`status`: `closed` / `refunded`; `order_type`: `takeaway` / `dine_in`;
`method`: `cash` / `card` / `sbp`; `refunded_sale_id` — ссылка на исходный чек при
возврате (возврат оформляем **отдельным чеком** со ссылкой, а не изменением
исходного — так сохраняется и сумма продажи, и факт возврата).

**Скидок и бонусов в модели нет** — значит, и нет колонок под них: ни
`discount_amount`, ни способа оплаты `loyalty`. Всё, что не моделируем, не
заводим в схему, иначе отчёты будут считать пустоту и создавать ложное
впечатление работающей аналитики. Вернёмся к этому отдельной задачей.

#### 2.4. Витрины

Витрины — это **материализованные** представления: считаются один раз при
сборке, а Metabase читает их как обычные таблицы.

Отдельного скрипта сборки витрин нет и не требуется: DDL всех шести витрин и
четырёх представлений лежит в [`scripts/schema.sql`](./scripts/schema.sql)
(`CREATE MATERIALIZED VIEW` / `CREATE VIEW`), а пересборка после загрузки
данных — `REFRESH MATERIALIZED VIEW` в
[`scripts/load-data.sh`](./scripts/load-data.sh) (шаг 3). Порядок применения:
`schema.sql` → `load-data.sh`.

Все шесть витрин считаются **напрямую из фактов и справочников** и друг от друга
не зависят. Зависимость есть только у представлений `v_yoy_*`: `v_yoy_day`
строится поверх `mv_sales_daily`, остальные три — поверх `mv_sales_period`.

**Во всех витринах учитываются только чеки со `status = 'closed'`** — возвраты
оформлены отдельными чеками и в аналитику не попадают.

> **Источник правды по витринам — [`scripts/schema.sql`](./scripts/schema.sql).**
> Здесь описание «что за витрина и почему такая»; полный DDL в плане не
> дублируется, чтобы не было двух расходящихся копий.

**Общее правило для всех витрин:** агрегация идёт по **бизнес-ключу**
(`store_code`, `cashier_code`, `product_sku`), а не по `id` версии. Иначе одна и
та же точка до и после ремонта имела бы разные `store_id`, и сравнение
год-к-году не соединилось бы — `revenue_prev` был бы `NULL`.

##### `mv_sales_daily` — продажи по дням

`(d, store_code, store_name, cluster_id) → checks, revenue, items`. База для
`v_yoy_day` (день к дню прошлого года). `mv_sales_period` из неё не строится —
она считает периоды напрямую из фактов.

##### `mv_sales_period` — периоды и сравнение год-к-году

Одна витрина на три гранулярности (`dow` — день недели внутри года, `week` —
календарная неделя, `month` — календарный месяц). Ключ периода — пара
`(period_type, year, period_num)`, где `period_num` = `dow` / `week` / `month`.

Главное — **колонки год-к-году считаются прямо в витрине** (self-join по сдвигу
года и `store_code`), поэтому в Metabase не нужно писать ни одного подзапроса:
`revenue_prev`, `revenue_delta`, `revenue_delta_pct`, `checks_prev`,
`checks_delta_pct`.

**Дельту можно свободно суммировать по кусту:** `delta = current − previous`
линейна по аддитиву, поэтому сумма дельт по кусту равна дельте суммы.

##### Представления под четыре сравнения

Тонкие представления поверх витрин — чтобы в Metabase выбирать понятное
название, а не «period_type = 'dow' AND ...»:

| Представление | Что сравнивает | Ключ соединения |
|---|---|---|
| `v_yoy_day` | календарный день к календарному дню прошлого года | `(d − 1 year, store_code)` |
| `v_yoy_dow` | день недели к дню недели прошлого года | `(year − 1, dow, store_code)` |
| `v_yoy_week` | неделя к неделе прошлого года | `(year − 1, week, store_code)` |
| `v_yoy_month` | месяц к месяцу прошлого года | `(year − 1, month, store_code)` |

> **Нюанс календарной недели.** Неделя определяется ISO-неделей
> (`dim_date.week`), а год в витрине — календарный. На границе года (неделя,
> попавшая на два года) сравнение уедет на неделю; для наших данных (март–май)
> это не проявляется, но для полного года придётся считать `year` как ISO-год.

##### `mv_product_popularity` — популярный продукт по часам и дням недели

`(d, dow, hour, store_code, product_sku, product_name) → qty, revenue, checks`
плюс оконные `slot_revenue`, `slot_share_pct`, `rank_in_slot`, `rank_in_hour`.

Отвечает на вопрос «что и когда любят»: в понедельник в 8 утра лидирует круассан
классический, в субботу в 18 — торт «Наполеон».

**Осторожно с `slot_share_pct`.** Окно считается по `(dow, hour)` **без разреза
по дате и точке**, а строки витрины — это `(d, dow, hour, точка, товар)`.
Поэтому `slot_share_pct` — доля конкретной строки в выручке всего слота, а не
доля товара в слоте. Для отчёта «доля товара в слоте» нужно агрегировать
витрину по `(dow, hour, product_sku)` и считать долю уже в отчёте.

То же касается `rank_in_slot`: ранг считается по выручке одной строки, поэтому
в лидеры выходят самые дорогие позиции, а не самые популярные, и при одинаковой
выручке ранг 1 получают сразу несколько строк (проверено 2026-12-06).

##### `mv_basket` — наполненность чека

`(d, store_code, cluster_id) → checks, avg_items, avg_check, avg_item_price,
one_item_checks, fat_checks`. `fat_checks` — чеки с 4+ позициями, именно они
дают основную выручку.

##### `mv_basket_mix` — состав чека по категориям

`(sale_id, category_id) → amount`, где `category_id` — **собственная категория
позиции** (`dim_product.category_id`), а не `parent_id`. Отвечает на вопрос «чем
именно наполнен чек»; название категории берётся join'ом с `dim_category`.

##### `mv_cashier_rating` — рейтинг кассиров

Витрина объединяет продажи кассиров по дням, а оконными функциями сразу считает
выручку за день, неделю и месяц, средний чек за день и выручку за смену
(без схлопывания строк), место кассира в рейтинге внутри своего куста и по всей
сети, и долю выручки кассира в выручке его пекарни за день.

Ключевые колонки: `cashier_code`, `cashier_name`, `position_name`,
`grade_level`, `checks_day`, `rev_day`, `avg_check_day`, `avg_items_day`,
`store_share_pct`, `rev_week`, `shifts_week`, `rev_per_shift_week`, `rev_month`,
`shifts_month`, `rev_per_shift_month`, `rank_network_day`, `rank_cluster_day`,
`rank_network_week`, `rank_network_month`, `percentile_month`.

**Почему это ложится на дашборды Metabase:**

- **Честное сравнение смен.** Кассиры работают по разным графикам (2/2 против
  5/2). Оконная `count(dc.d) OVER (...)` сама считает число рабочих дней кассира
  в неделе и месяце, поэтому рейтинг строится по средней выручке за смену
  (`rev_per_shift_month`), а не по валу.
- **Два уровня сравнения.** `rank_network_*` — топ продажников всей сети,
  `rank_cluster_*` — лидер внутри конкретного куста.
- **Вклад в смену.** `store_share_pct` показывает, какую долю выручки точки
  закрыл конкретный сотрудник.
- **Атрибуты сотрудника — на дату чека.** `position_name` и `cashier_name`
  берутся из версии, действовавшей в день чека, а не из актуальной: иначе
  рейтинг за март показывал бы кассира уже с повышением, которого тогда ещё не
  было.
- **Простые запросы.** Никаких подзапросов: выбираем фильтр `d = вчера` (или
  `month = текущий месяц`) и сортируем по `rank_network_day` либо
  `rank_network_month`.

**Оговорка по `shifts_*`.** Считаются дни, в которые у кассира **были продажи**,
а не все смены по графику. Для кассира с недельным отпуском это занижает
`rev_per_shift`. Точный «сменный» KPI требует отдельного справочника расписания —
это осознанно оставлено за рамками модели.

**Оговорка по `percentile_month`.** Перцентиль считается по строкам витрины
(день × кассир), а `rev_month` у сотрудника повторяется в каждой его дневной
строке. Поэтому `percentile_month` нельзя читать как «место кассира среди
кассиров» — для отчёта нужен `DISTINCT` по кассиру или агрегация.

##### Порядок сборки и пересборки

| Шаг | Объект | Зависит от |
|---|---|---|
| 1 | таблицы и индексы | — (DDL в `schema.sql`) |
| 2 | загрузка данных | справочники → факты; `load-data.sh`, шаги 1–2 |
| 3 | `mv_sales_daily`, `mv_sales_period`, `mv_basket`, `mv_basket_mix`, `mv_product_popularity`, `mv_cashier_rating` | факты + справочники; между собой не зависят |
| 4 | `v_yoy_day`, `v_yoy_dow`, `v_yoy_week`, `v_yoy_month` | `v_yoy_day` ← `mv_sales_daily`; остальные ← `mv_sales_period` |

Витрины **не обновляются автоматически**: пересборка — явное действие
(`REFRESH MATERIALIZED VIEW`; в `load-data.sh` это шаг 3), иначе отчёт может
показать данные разной свежести. `dim_date` и `dim_time` — справочники, они
приходят из генератора вместе с остальными.

### 3. Генерация данных

#### 3.1. Объём

Фактический прогон генератора (seed 20260301, полный объём):

| Что | Сколько |
|---|---|
| Периоды | март–май 2026 и март–май 2025 (184 дня, сравнение год-к-году) |
| Точки | 10 (3 куста: 4 + 3 + 3); **15 версий** — `ST-03` ремонт, `ST-06` закрыта по штрафам с 2026-05-15, `ST-07` реновация |
| Сотрудники | 40 человек, **51 версия** — найм, повышения, переводы, увольнения |
| Товары | 53 SKU, **106 версий** — повышение цен с 2026-05-01 и вывод `CLD-AMT-075` из ассортимента |
| Чеков | **654 612** (включая возвраты), в среднем ~380 на точку в день |
| Строк позиций | **1 895 412** (в среднем 2,9 позиции на чек) |
| Платежей | **738 761** (в среднем 1,13 способа на чек) |
| CSV на диске | **134 МБ** |
| Время генерации | ~7 секунд на ноутбуке |

Точка `ST-10` открылась в сентябре 2025, поэтому в марте–мае 2025 её ещё не было:
сравнение «сеть 2026 против сети 2025» показывает рост, часть которого — это
расширение сети, а не рост продаж на точку. Сравнение по **кусту** корректно.

Закрытая по штрафам `ST-06` и ремонт `ST-03` дают в отчётах не только рост:
точка `ST-06` в мае 2026 перестаёт приносить выручку — это видно в витринах как
отсутствие строк, а не как нули.

#### 3.2. Модель спроса

Базовый чек/день на точку раскладывается по:

- **дню недели**: будни ~0,85 от среднего, пятница ~1,15, суббота ~1,35, воскресенье ~1,1;
- **месяцу**: в марте–мае есть праздники, в майских выходных продажи проседают;
- **часу**: завтрак 7–10 (пик 8–9), обед 12–14, вечер 17–19 (пик 18–19);
- **году**: 2026 против 2025 — рост сети и смена структуры оплаты;
- **кусту**: «куст» делит проходимость — сумма по 3–4 соседним точкам колеблется
  сильнее, чем по одной точке.

Средний чек 350–700 ₽. **Скидок нет**, поэтому `total_amount` = сумма позиций.
Способы оплаты: карта 60%, СБП 25%, наличные 15% — и рост доли СБП с 2025 на
2026 (правдоподобный тренд, на нём строится один из отчётов).

**Разброс между сотрудниками.** Чтобы рейтинг кассиров вообще что-то значил,
выручка за смену у разных людей должна различаться. Поэтому у кассиров:
разные должности (стажёр / кассир / старший смены → разный уровень
выручки и разная скорость обслуживания), разный стаж (новичок работает третьим месяцем
и продаёт меньше; дата найма — это `valid_from` первой версии сотрудника), разный график (2/2 против 5/2 —
отсюда `shifts_week`/`shifts_month` в витрине рейтинга) и разброс по часам
(утренняя смена обслуживает кофе, вечерняя — выпечку и торты).

#### 3.3. Наполнение чека

Чек набирается **по категориям**, а не равномерно из меню:

- базовый состав — хлеб (всегда) + один сэндвич или слойка;
- кофе добавляется с вероятностью ~0,45, холодный напиток ~0,12;
- «сладкое» (пирожное/макарон) — с вероятностью ~0,3;
- выпечка (пирожок) — ~0,25;
- торт — редко, ~0,02 (и он сразу поднимает чек до 1000+ ₽);
- количество позиции — 1..4 с убывающими вероятностями.

Из этого и складывается распределение наполненности: большинство чеков — 1–3
позиции, «толстые» чеки (4+) редки, и именно они дают выручку.

Один и тот же товар может встретиться в чеке двумя строками (например, два
капучино) — поэтому у позиции есть `line_no`, а уникальность на уровне позиции
это `(sale_id, line_no)`, а не `(sale_id, product_id)`.

#### 3.4. Инструменты

- **Язык:** Python 3, только стандартная библиотека (`random`, `datetime`, `csv`) —
  без pandas: генератор должен запускаться на любой машине без установки
  зависимостей и без virtualenv.
- **Детерминизм:** фиксированный `seed`, записанный в репозитории рядом с
  генератором. Набор данных воспроизводится побайтно — это и есть причина, по
  которой CSV не нужно версионировать.
- **Меню:** держится в репозитории отдельным файлом (`menu.csv`) — из него
  берутся и названия позиций, и цены. Правки меню в одном месте меняют и
  данные, и справочник `dim_product`.
- **Справочники генерируются тем же скриптом:** `dim_cluster` (3 куста),
  `dim_store` (10 точек), `dim_position` (3 должности), `dim_cashier` (~40
  сотрудников; версии по найму, повышению, переводу и увольнению, `status`
  вместо `is_active`, дата найма — `valid_from` первой версии), `dim_category`
  (10 категорий), `dim_product` (~53 SKU), `dim_date` (все дни двух периодов с
  `year`/`quarter`/`month`/`week`/`dow`/выходными/праздниками) и `dim_time`
  (24 часа с частями суток).
- **Формат:** UTF-8, разделитель `,`, заголовок в первой строке, даты в ISO-8601.
- **Файлы:** `fact_sale.csv`, `fact_sale_item.csv`, `fact_payment.csv`, `dim_*.csv` — в
  каталоге `docs/phase-2/data/`, который **не** коммитится (в `.gitignore`).
- **Где лежит код:** [`docs/phase-2/scripts/`](./scripts/) —
  `generate-sales.py` (генератор), `schema.sql` (DDL), `menu.csv` (меню),
  `load-data.sh` (загрузка в БД и пересборка витрин), `README.md` (порядок
  работы). В `.gitignore` добавлено исключение `!docs/phase-2/scripts/` —
  учебные скрипты версионируются обычным `git add -A`, в отличие от прочих
  локальных скриптов.

#### 3.5. Загрузка в базу

Массовая загрузка — через `\copy`, а не INSERT: клиент читает файл на хосте и
отдаёт поток на stdin, серверу доступ к файловой системе хоста не нужен.

```sh
# на ноде; команда выполняется внутри jail'а pg
# роль указываем явно: bastille cmd выполняет команду от root, а без -U psql и
# createdb подключаются ролью root, которой в кластере нет
sudo bastille cmd pg createdb -U postgres hlebushki
sudo bastille cmd pg psql -U postgres -d hlebushki -c '\copy fact_sale FROM /dev/stdin WITH (FORMAT csv, HEADER true)' < fact_sale.csv
```

Данные генерируются локально на Mac, копируются на ноду (`scp`) и грузятся
внутрь jail'а. Проверка целостности: количество строк в CSV == `count(*)` в БД.

**Порядок загрузки — по внешним ключам.** Сначала справочники, потом факты,
потом строки позиций и платежей:

```sh
for t in dim_cluster dim_store dim_position dim_cashier dim_category dim_product dim_date dim_time; do
  sudo bastille cmd pg psql -U postgres -d hlebushki -c "\\copy $t FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < "$t.csv"
done
sudo bastille cmd pg psql -U postgres -d hlebushki -c "\\copy fact_sale FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < fact_sale.csv
sudo bastille cmd pg psql -U postgres -d hlebushki -c "\\copy fact_sale_item FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < fact_sale_item.csv
sudo bastille cmd pg psql -U postgres -d hlebushki -c "\\copy fact_payment FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < fact_payment.csv
```

Иначе первая же вставка в `fact_sale` упрётся в FK на ещё не загруженный
`dim_store`.

---

### Шаги и результат Дня 6

**Цель:** поднять два jail'а аналитики — `pg` (`10.10.10.20`) и `metabase`
(`10.10.10.21`) — и связать их так, чтобы Metabase работала поверх нашей БД.

План дня — в разделе 1 «Архитектура» этого файла.

#### Шаги 1–2. Оба jail'а — через шаблоны

В отличие от Дня 4, где jail `web` создавался ручной командой, здесь оба
сервиса подняты **шаблонами** — то есть сразу декларативно. Шаблоны в
репозитории: [`templates/pg/Bastillefile`](./templates/pg/Bastillefile),
[`templates/metabase/Bastillefile`](./templates/metabase/Bastillefile) и
[`templates/metabase/metabase.conf`](./templates/metabase/metabase.conf) — в
репозитории они **с плейсхолдерами вместо паролей**.

**Шаблон `pg`:**

```
# --- Права jail'а: System V IPC для shared memory PostgreSQL ---
CONFIG set allow.sysvipc 1
RESTART

# --- Установка пакетов ---
CMD pkg install -y postgresql17-server postgresql17-client postgresql17-contrib

# --- Инициализация и первый старт ---
SYSRC postgresql_enable="YES"
CMD service postgresql initdb
CMD service postgresql start

# --- Создание пользователя и базы для Metabase ---
CMD su - postgres -c "psql -c \"CREATE USER metabase WITH PASSWORD '...'\""
CMD su - postgres -c "psql -c \"CREATE DATABASE metabase OWNER metabase;\""
CMD su - postgres -c "psql -d metabase -c \"CREATE EXTENSION IF NOT EXISTS citext;\""

# --- Открытие сетевого доступа для подсети 10.10.10.0/24 ---
CMD sed -i '' "s/^#listen_addresses = 'localhost'/listen_addresses = '*'/" /var/db/postgres/data17/postgresql.conf
CMD sh -c 'echo "host    metabase        metabase        10.10.10.0/24           scram-sha-256" >> /var/db/postgres/data17/pg_hba.conf'

# --- Перезапуск для применения сетевых настроек ---
CMD service postgresql restart
```

- **`listen_addresses = '*'` + правило в `pg_hba.conf`** — PostgreSQL слушает на
  всех адресах jail'а, а доступ ограничен подсетью jail'ов и `scram-sha-256`;
  из интернета до `10.10.10.20:5432` маршрута нет, `rdr` для него не заведён;

## Грабли

Короткий список того, что выяснилось по ходу дней; подробный разбор — в
соответствующих разделах файла.

- **Витрины агрегируют по бизнес-ключу, а не по id версии** (раздел 2.4): у точки
  до и после ремонта разные id, и сравнение год-к-году по `store_id` не соединится.
- **`slot_share_pct` и `rank_in_slot` считаются по окну `(dow, hour)` без разреза
  по дате и точке** (раздел 2.4): для отчёта витрину нужно агрегировать по
  `(dow, hour, product_sku)`.
- **`percentile_month` — по строкам (день × кассир), а не по кассирам** (раздел 2.4).
- **`mv_basket_mix` берёт категорию позиции, а не `parent_id`**: `parent_id` в
  данных всегда пуст, витрина на нём давала бы `category_id = NULL`.
- **`psql` и `createdb` внутри jail'а требуют `-U postgres`**: `bastille cmd`
  выполняет команду от root, роли `root` в кластере нет.
- **Загрузка — через `\copy`, а не `COPY`**: файл лежит на хосте, серверу доступ
  к файловой системе хоста не нужен.
- **Шаблон `pg` не идемпотентен по `CREATE ROLE` / `CREATE DATABASE`** — повторное
  применение на этом шаге упадёт; правило `pg_hba.conf` при этом не дублируется.

## Артефакты

- [`scripts/schema.sql`](./scripts/schema.sql) — DDL схемы, справочники SCD2, витрины и представления
- [`scripts/generate-sales.py`](./scripts/generate-sales.py) — генератор данных, фиксированный seed
- [`scripts/menu.csv`](./scripts/menu.csv) — меню, единственный источник правок ассортимента
- [`scripts/load-data.sh`](./scripts/load-data.sh) — загрузка CSV в БД и пересборка витрин
- [`scripts/README.md`](./scripts/README.md) — порядок работы
- [`templates/pg/Bastillefile`](./templates/pg/Bastillefile) — шаблон jail'а `pg`

## Приёмка (тестирование)

Отметки: ✅ — проверено выводом команд с ноды (дата), ⬜ — проверить.
Весь SQL — от роли `postgres`:
`sudo bastille cmd pg psql -U postgres -d hlebushki -c "..."` (без `-U` клиент
упадёт на роли `root`).

### 5.1. Схема и загрузка

**✅ Объекты БД (2026-12-05).** `\dt` — 11 таблиц, `\dm` — 6 материализованных
витрин, `\dv` — 4 представления, владелец `postgres`.

**✅ Объёмы фактов (2026-12-05).** 654 612 чеков, 1 895 412 позиций, 738 761
платёж — сходится с CSV (в файле на строку больше: заголовок).

**✅ Справочники и версии (2026-12-05).** 15 версий точек, 51 версия кассиров,
106 версий товаров, 184 даты, 10 категорий, 3 куста, 3 должности, 24 часа.

**✅ Статусы чеков (2026-12-05).** `closed` 649 427, `refunded` 5 185.

**✅ Sequences сдвинуты после загрузки (2026-12-06).** В CSV id'ы явные,
`load-data.sh` сдвигает последовательности; `last_value` равен `max(id)` во всех
трёх таблицах.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select last_value from fact_sale_id_seq)       as sale_seq,
       (select max(id)     from fact_sale)            as sale_max,
       (select last_value from fact_sale_item_id_seq) as item_seq,
       (select max(id)     from fact_sale_item)       as item_max,
       (select last_value from fact_payment_id_seq)   as pay_seq,
       (select max(id)     from fact_payment)         as pay_max;"
```

Факт (2026-12-06): 654 612 = 654 612, 1 895 412 = 1 895 412, 738 761 = 738 761.

### 5.2. SCD Type 2

**✅ Одна текущая версия на бизнес-ключ (2026-12-05).** Дублей текущих записей 0.

**✅ Чеки внутри действия версий (2026-12-05).** Полуинтервал
`[valid_from, valid_to)`, нарушений 0.

**✅ Цена позиции равна `list_price` версии (2026-12-05).** Расхождений 0.

**✅ Цепочки версий точек (2026-12-05).** `ST-07` — 3 версии, `ST-03` — 3,
`ST-06` — 2, остальные по одной.

**✅ Точка в статусе не `open` чеков не создаёт (2026-12-06).** Чеков на
версиях со статусом не `open` (ремонт `ST-03`, реновация `ST-07`, закрытие
`ST-06` с 2026-05-15) — 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) as checks_on_non_open
from fact_sale s join dim_store st on st.id = s.store_id
where st.status <> 'open';"
```

Факт (2026-12-06): 0.

**✅ Уволенный кассир не работает (2026-12-06).** Чеков на версиях со статусом
`fired` — 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) as checks_by_fired
from fact_sale s join dim_cashier c on c.id = s.cashier_id
where c.status = 'fired';"
```

Факт (2026-12-06): 0.

**✅ Выведенная из меню позиция не попадает в чеки (2026-12-06).** Позиций на
неактивных версиях товара (`CLD-AMT-075` выведен с 2026-04-01) — 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) as items_on_inactive
from fact_sale_item si join dim_product p on p.id = si.product_id
where p.status = 'inactive';"
```

Факт (2026-12-06): 0.

### 5.3. Ссылочная целостность

**✅ Факты без справочников (2026-12-06).** Все четыре счётчика — 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select count(*) from fact_sale s left join dim_store   st on st.id  = s.store_id   where st.id  is null) as no_store,
       (select count(*) from fact_sale s left join dim_cashier c  on c.id   = s.cashier_id where c.id   is null) as no_cashier,
       (select count(*) from fact_sale s left join dim_date    d  on d.date = s.date_id    where d.date is null) as no_date,
       (select count(*) from fact_sale s left join dim_time    t  on t.hour = s.hour       where t.hour is null) as no_hour;"
```

Факт (2026-12-06): 0 / 0 / 0 / 0.

**✅ Позиции, платежи и возвраты (2026-12-06).** Все четыре счётчика — 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select count(*) from fact_sale_item si left join fact_sale   s on s.id = si.sale_id    where s.id is null) as item_no_sale,
       (select count(*) from fact_sale_item si left join dim_product p on p.id = si.product_id where p.id is null) as item_no_product,
       (select count(*) from fact_payment   p  left join fact_sale   s on s.id = p.sale_id     where s.id is null) as pay_no_sale,
       (select count(*) from fact_sale s left join fact_sale r on r.id = s.refunded_sale_id
         where s.refunded_sale_id is not null and r.id is null) as bad_refund;"
```

Факт (2026-12-06): 0 / 0 / 0 / 0.

### 5.4. Витрины

**✅ Все шесть собраны и непустые (2026-12-05).** `mv_sales_daily` 1 532 строки,
`mv_sales_period` 438, `mv_basket` 1 532, `mv_basket_mix` 1 882 932,
`mv_product_popularity` 763 703, `mv_cashier_rating` 3 058.

**✅ `mv_basket_mix`: категория не NULL (2026-12-05).** Строк с
`category_id IS NULL` — 0. Всего 1 882 932 — ровно столько пар
`(sale_id, category_id)` получается по чекам со `status = 'closed'`.

**✅ Возвраты не попадают в витрины (2026-12-06).** Сумма `checks` в
`mv_sales_daily` и в `mv_basket` равна числу закрытых чеков — 649 427.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select sum(checks) from mv_sales_daily)                   as checks_daily,
       (select sum(checks) from mv_basket)                        as checks_basket,
       (select count(*)     from fact_sale where status='closed') as closed_facts;"
```

Факт (2026-12-06): 649 427 / 649 427 / 649 427.

**✅ Сравнение год-к-году сходится с ручным расчётом (2026-12-06).** Сравнивать
надо **суммы**, а не `sum(revenue_delta)`: у точки `ST-10`, которой в 2025 году
ещё не было, `revenue_prev` равен NULL и в сумму дельт не попадает.

```sh
# из представления
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select sum(revenue) as cur, sum(revenue_prev) as prev
from v_yoy_month where year = 2026 and month = 5;"

# вручную из фактов
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select sum(total_amount) from fact_sale s join dim_date d on d.date = s.date_id
         where s.status = 'closed' and d.year = 2026 and d.month = 5) as cur_manual,
       (select sum(total_amount) from fact_sale s join dim_date d on d.date = s.date_id
         where s.status = 'closed' and d.year = 2025 and d.month = 5) as prev_manual;"
```

Факт (2026-12-06): `cur` = `cur_manual` = 71 876 178,00; `prev` = `prev_manual` =
50 340 605,00 — до копейки.

**✅ Построчная сверка дельты (2026-12-06).** В представлениях `v_yoy_*` колонки
`revenue_delta` нет — только `revenue_delta_pct`; абсолютная дельта лежит в
`mv_sales_period`. По `v_yoy_month` дельты в процентах сошлись с ручным расчётом;
у `ST-10` `revenue_prev`, `revenue_delta_pct` и ручная дельта — NULL (точки не
было в 2025 году, это не ноль).

Абсолютную дельту построчно можно сверить так:

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select store_code, revenue, revenue_prev, revenue_delta,
       round(revenue - revenue_prev, 2) as delta_manual
from mv_sales_period
where period_type = 'month' and year = 2026 and period_num = 5
order by store_code;"
```

Ожидание: `revenue_delta` = `delta_manual` у всех точек, кроме `ST-10`.

**✅ Рейтинг кассиров не вырожден (2026-12-06).** Лидер дня 2026-05-20 —
`EMP-018` Нестерова Лидия, 243 127,00 ₽, `rank_network_day` = 1.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select d, cashier_code, cashier_name, rev_day, rank_network_day
from mv_cashier_rating where d = DATE '2026-05-20' and rank_network_day = 1;

select min(percentile_month) as p_min, max(percentile_month) as p_max,
       min(rev_per_shift_month) as rps_min, max(rev_per_shift_month) as rps_max,
       count(distinct rev_per_shift_month) as distinct_rps
from mv_cashier_rating where year = 2026 and month = 5;"
```

Факт (2026-12-06): лидер один; `p_min` = 0,00, `p_max` = 0,96; `distinct_rps` = 39
— выручка за смену различается, рейтинг не вырожден.

**Про `percentile_month`.** Значение лежит в [0; 1], но считается по строкам
витрины (день × кассир), а `rev_month` у сотрудника повторяется в каждой его
дневной строке. Читать его как «место кассира среди кассиров» нельзя — для
отчёта нужен `DISTINCT` по кассиру или агрегация.

**✅ Доля кассира в выручке точки (2026-12-06).**

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select min(store_share_pct) as min_share, max(store_share_pct) as max_share,
       round(avg(store_share_pct), 1) as avg_share,
       round(count(*)::numeric / count(distinct (d, store_code)), 2) as cashiers_per_store_day
from mv_cashier_rating where d = DATE '2026-05-20';"
```

Факт (2026-12-06): минимум 10,2 %, максимум 100,0 % (в точке-день работал один
кассир), среднее 52,9 % при 1,89 кассира на точку в день — как и ожидалось.

**✅ Популярность по слотам (2026-12-06).** Окно в витрине считается по
`(dow, hour)` без разреза по дате и точке: `sum(revenue)` строк слота совпал с
`slot_revenue` во всех проверенных слотах.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select dow, hour, round(sum(revenue), 2) as slot_sum, round(max(slot_revenue), 2) as slot_total
from mv_product_popularity group by 1, 2 order by 1, 2 limit 10;"
```

Факт (2026-12-06): `slot_sum` = `slot_total` во всех десяти проверенных слотах
(например, 2 801 487,00 и 5 007 150,00).

**Про `rank_in_slot`.** Ранг считается по выручке **одной строки**
(дата × точка × товар), поэтому в лидеры слота выходят самые дорогие позиции, а
не самые популярные: в понедельник в 7–9 утра лидирует «Пирог с лососем»
(4 928,00 и 7 392,00 ₽ за строку). Кроме того, `dense_rank` при одинаковой
выручке даёт ранг 1 сразу нескольким строкам — лидеров в слоте может быть
несколько. Для отчёта «что любят в слот» витрину нужно агрегировать по
`(dow, hour, product_sku)` и ранжировать уже суммы. Ожидание «утром лидируют кофе
и круассан» из первой версии инструкции было неверным.

**✅ Распределение чеков по числу позиций (2026-12-06).**

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select items_count, count(*) as checks from fact_sale where status = 'closed'
group by 1 order by 1;"
```

Факт (2026-12-06): 1 — 40 150, 2 — 190 115, 3 — 251 022, 4 — 134 123,
5 — 31 170, 6 — 2 786, 7 — 60, 8 — 1. Чеки на 1–3 позиции — 481 287 из 649 427
(74 %), «толстые» (4+) — 168 140 (26 %).

**✅ Доля чеков с тортом: «толстые» против всех (2026-12-06).** Среди чеков на
4+ позиции доля с тортом — 4,9 %, среди всех — 2,0 %.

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

Факт (2026-12-06): 4,9 % против 2,0 % — «толстые» чеки действительно чаще
содержат торт. Код категории «Торты» — `tort`, «Пирожные» — `cakes`.

### Итог

**Раздел закрыт 2026-12-06.** Проверены все пункты 5.1–5.4:

- **5.1 Схема и загрузка** — объекты БД, объёмы фактов, справочники и версии,
  статусы чеков, sequences сдвинуты;
- **5.2 SCD Type 2** — одна текущая версия на бизнес-ключ, чеки внутри действия
  версий, цены из версий, цепочки версий точек, чеки на не-`open` версиях,
  уволенные кассиры, выведенные из меню позиции;
- **5.3 Ссылочная целостность** — факты без справочников, позиции, платежи,
  ссылки возвратов;
- **5.4 Витрины** — все шесть собраны, `mv_basket_mix` без NULL, возвраты не
  попадают, год-к-году, рейтинг кассиров, доля кассира, слоты, распределение
  чеков, доля чеков с тортом.

Проверки BI и стенда вынесены в
[`08-metabase-reports.md`](./08-metabase-reports.md) → раздел 8 «Чек-лист
Дня 8» (подразделы 8.1 и 8.2).

---
