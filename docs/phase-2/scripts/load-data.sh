#!/bin/sh
# =====================================================================
# Загрузка CSV-файлов в PostgreSQL (jail pg) и пересборка витрин.
#
# Порядок загрузки — ПО ВНЕШНИМ КЛЮЧАМ: сперва справочники, потом факты,
# потом строки позиций и платежей. Иначе первая же вставка в fact_sale
# упрётся в ещё не загруженный dim_store.
#
# Использование:
#   ./load-data.sh [каталог-с-CSV]      # по умолчанию ../data
#
# Переменные окружения:
#   JAIL=pg        — jail с PostgreSQL
#   DB=hlebushki   — имя базы
#   DBUSER=postgres — роль PostgreSQL. bastille cmd выполняет команду в jail'е от
#                     root, а без -U psql подключается ролью текущего пользователя
#                     ОС, то есть root — такой роли в кластере нет
#
# CSV копируется через \copy (поток на stdin), потому что файлы лежат на
# хосте, а сервер PostgreSQL читает файлы уже внутри jail'а.
#
# Соглашение об именах: имя файла = имя таблицы + .csv (fact_sale.csv,
# dim_store.csv и т.д.). Именно так их пишет generate-sales.py, и именно по
# имени таблицы их ищет copy_table.
# =====================================================================

set -e

JAIL="${JAIL:-pg}"
DB="${DB:-hlebushki}"
DBUSER="${DBUSER:-postgres}"
DATA_DIR="${1:-../data}"

if [ ! -d "${DATA_DIR}" ]; then
    echo "Каталог с CSV не найден: ${DATA_DIR}" >&2
    exit 1
fi

psql_jail() {
    sudo bastille cmd "${JAIL}" psql -U "${DBUSER}" -d "${DB}" "$@"
}

copy_table() {
    _table="$1"
    _file="${DATA_DIR}/$1.csv"
    if [ ! -f "${_file}" ]; then
        echo "Нет файла ${_file}" >&2
        exit 1
    fi
    echo "  -> ${_table}"
    sudo bastille cmd "${JAIL}" psql -U "${DBUSER}" -d "${DB}" \
        -c "\copy ${_table} FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < "${_file}"
}

# Последовательности serial после загрузки с явными id: сдвигаем за
# последний вставленный id, иначе следующий INSERT без id будет
# конфликтовать с уже существующими строками.
reset_seq() {
    _table="$1"
    psql_jail -t -c \
        "SELECT setval(pg_get_serial_sequence('${_table}','id'), COALESCE((SELECT max(id) FROM ${_table}), 1))" \
        >/dev/null
}

echo "=== 1. Справочники ==="
for t in dim_cluster dim_store dim_position dim_cashier dim_category dim_product dim_date dim_time; do
    copy_table "${t}"
done
for t in dim_cluster dim_store dim_position dim_cashier dim_category dim_product; do
    reset_seq "${t}"
done

echo "=== 2. Факты ==="
copy_table fact_sale
reset_seq fact_sale
copy_table fact_sale_item
reset_seq fact_sale_item
copy_table fact_payment
reset_seq fact_payment

echo "=== 3. Пересборка витрин ==="
for v in mv_sales_daily mv_sales_period mv_basket mv_basket_mix mv_product_popularity mv_cashier_rating; do
    echo "  -> ${v}"
    psql_jail -c "REFRESH MATERIALIZED VIEW ${v}"
done

echo "=== 4. Сверка ==="
psql_jail -c "
SELECT 'fact_sale'      AS t, count(*) FROM fact_sale
UNION ALL SELECT 'fact_sale_item', count(*) FROM fact_sale_item
UNION ALL SELECT 'fact_payment',  count(*) FROM fact_payment
UNION ALL SELECT 'dim_cashier',  count(*) FROM dim_cashier
UNION ALL SELECT 'dim_product',  count(*) FROM dim_product;"

echo "Готово. Сверьте строки с числом строк в CSV."
