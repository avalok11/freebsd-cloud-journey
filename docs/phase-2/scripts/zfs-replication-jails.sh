#!/bin/sh
# ZFS replication: дерево jail'ов master -> fbsd-2-sel (реплика)
#
# Устанавливается на master'е в /usr/local/sbin/zfs-replication-jails.sh.
# Запускается от root вручную или из cron.
#
# Имя отдельное: zfs-replication.sh из Фазы 1 реплицирует данные в
# zroot/tank/repl, этот скрипт — дерево jail'ов в отдельный приёмник
# zroot/tank/repl-jails под отдельной учёткой zfs-repl-jails.
#
# Схема доступа:
#   - приватный ключ zfs_repl_jails лежит на master (/root/.ssh/zfs_repl_jails),
#     сертификат — рядом с ключом: /root/.ssh/zfs_repl_jails-cert.pub
#     (ssh ищет сертификат по шаблону <имя_ключа>-cert.pub; иначе предъявит
#     «голый» публичный ключ, и zfs-repl-jails его не примет)
#   - на replica работает сервисная учётка zfs-repl-jails с force-command,
#     который ПОДМЕНЯЕТ любую команду клиента на
#     `zfs receive -u -F zroot/tank/repl-jails`
#   - sudo на replica не используется: права выданы через `zfs allow`
#   - поток принимается с -u: jail'ы на реплике не монтируются

set -eu

# FreeBSD /bin/sh поддерживает pipefail (расширение, не POSIX). Нужен, чтобы
# ошибка в `zfs send` не осталась незамеченной: в конвейере без pipefail
# проверяется только код возврата последней команды (ssh).
set -o pipefail

DATASET="zroot/tank/jails"
REPLICA="zfs-repl-jails@172.16.0.4"
KEY="/root/.ssh/zfs_repl_jails"
SNAP_TAG="jails"
STATE="/var/db/zfs-replication/last-snapshot-jails"
STAMP=$(date +%Y%m%d-%H%M)

umask 077

# --- 1. Снимок всего дерева jail'ов -----------------------------------------
# Один рекурсивный снапшот забирает jail'ы, релизы и вложенные датасеты
# (в том числе pg с базой).
LATEST="${DATASET}@${SNAP_TAG}-${STAMP}"
zfs snapshot -r "$LATEST"

echo "Сделан снапшот: $LATEST"

# --- 2. Отправка: полная или инкрементальная -------------------------------
# Источник истины для маркера — master: force-command на replica превращает
# любой запрос в `zfs receive`, список снапшотов оттуда не получить.
if [ -f "$STATE" ]; then
    PREV=$(cat "$STATE")
    if zfs list -t snapshot -H -o name "$PREV" >/dev/null 2>&1; then
        echo "Инкрементальная отправка: $PREV -> $LATEST"
        zfs send -R -I "$PREV" "$LATEST" \
            | ssh -i "$KEY" -o BatchMode=yes "$REPLICA"
    else
        # PREV удалён на master (например, ротацией) — инкремент невозможен,
        # отправляем полный поток.
        echo "Прежний снапшот $PREV не найден, отправляю полностью"
        zfs send -R "$LATEST" \
            | ssh -i "$KEY" -o BatchMode=yes "$REPLICA"
    fi
else
    echo "Первая отправка, полный поток: $LATEST"
    zfs send -R "$LATEST" \
        | ssh -i "$KEY" -o BatchMode=yes "$REPLICA"
fi

# ВАЖНО: после ssh НИЧЕГО не передаётся. Форма
#   `... | ssh zfs-repl-jails@172.16.0.4 sudo zfs receive ...`
# не работает: force-command подменяет команду целиком, и ssh ответит
# «permission denied» на попытку zfs receive. Правильная форма — оставить
# только адрес узла.

# --- 3. Обновление маркера --------------------------------------------------
# Пишется только после успешной отправки: при ошибке ssh или zfs receive
# `set -e` прерывает скрипт, маркер остаётся прежним, и следующий запуск
# повторит ту же отправку.
install -d -m 700 "$(dirname "$STATE")"
echo "$LATEST" > "$STATE"

echo "Готово: $LATEST отправлен на $REPLICA"
