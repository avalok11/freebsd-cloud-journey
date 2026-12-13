# Шпаргалка: psql

Подключение к PostgreSQL в jail'е `pg`, осмотр схемы, выгрузка.

## Подключение

| Команда | Что делает |
|---|---|
| `psql -U postgres -d hlebushki` | подключиться к базе |
| `psql -h 10.10.10.20 -U metabase_ro -d hlebushki` | по TCP с адреса jail'а |
| `psql "postgresql://user:pass@10.10.10.20:5432/hlebushki"` | по URI |
| `psql -U postgres -d hlebushki -c "select 1"` | выполнить запрос и выйти |
| `psql -U postgres -d hlebushki -f schema.sql` | выполнить файл |
| `bastille cmd pg psql -U postgres -d hlebushki -c "..."` | то же самое с ноды, внутри jail'а |
| `psql -U postgres -tAc "show hba_file"` | путь к `pg_hba.conf` |
| `psql -U postgres -c "select pg_reload_conf()"` | перечитать конфигурацию |

**Без `-U postgres` не подключится:** `bastille cmd` выполняет команду от root, а
роли `root` в кластере нет — будет `role "root" does not exist`.

## Внутри psql

| Команда | Что делает |
|---|---|
| `\l` | список баз |
| `\c <база>` | сменить базу |
| `\dt` | таблицы |
| `\dv` | представления |
| `\dm` | материализованные представления |
| `\di` | индексы |
| `\du` | роли и права |
| `\d <объект>` | структура таблицы или представления |
| `\d+ <объект>` | структура с комментариями и размерами |
| `\x` | расширенный вывод по одной записи |
| `\timing` | время выполнения запроса |
| `\i <файл>` | выполнить SQL из файла |
| `\o <файл>` | писать вывод в файл |
| `\q` | выйти |
| `\?` | справка |

## Частые запросы

| Запрос | Что показывает |
|---|---|
| `select count(*) from fact_sale` | объём данных |
| `REFRESH MATERIALIZED VIEW mv_sales_daily` | пересобрать витрину |
| `select type, database, user_name, address, auth_method, error from pg_hba_file_rules` | правила `pg_hba.conf` |
| `select usename, client_addr, state from pg_stat_activity` | кто подключён |
| `select pg_size_pretty(pg_database_size('hlebushki'))` | размер базы |
| `set statement_timeout = '10s'` | ограничить время запроса |

## Выгрузка и загрузка

| Команда | Что делает |
|---|---|
| `pg_dump -U postgres hlebushki > dump.sql` | логический дамп |
| `pg_dump -Fc -U postgres hlebushki > dump.dump` | сжатый дамп |
| `psql -U postgres -d hlebushki -f dump.sql` | восстановить из дампа |
| `\copy fact_sale TO 'file.csv' WITH (FORMAT csv, HEADER)` | выгрузить таблицу в CSV |
| `\copy fact_sale FROM 'file.csv' WITH (FORMAT csv, HEADER)` | загрузить CSV |

`\copy` работает на стороне клиента: файл читается там, где запущен psql.
`COPY` работает на стороне сервера и требует доступа сервера к файлу.

## Наш стенд

- БД `hlebushki` — в jail'е `pg` (10.10.10.20); метабаза Metabase — в базе `metabase` там же.
- Роль `metabase_ro` — только чтение; правило `pg_hba.conf`: `host hlebushki metabase_ro 10.10.10.0/24 scram-sha-256`.
- Схема: 8 справочников (SCD Type 2 на точках, кассирах, товарах), 3 факта, 6 витрин, 4 представления.
- Данные: 654 612 чеков, 1 895 412 позиций, 738 761 платёж.
- Витрины не обновляются сами: после дозагрузки нужен `REFRESH MATERIALIZED VIEW` (в `load-data.sh` это шаг 3).
- Из jail'а `metabase` подключение идёт по TCP; с ноутбука — через SSH-туннель на 5432.
