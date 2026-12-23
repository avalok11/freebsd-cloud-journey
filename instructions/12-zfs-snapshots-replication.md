# Шпаргалка: снапшоты и репликация ZFS

Снимки, откат, клоны и перенос датасетов между нодами.

## Снапшоты

| Команда | Что делает |
|---|---|
| `zfs snapshot tank/data@имя` | снимок датасета |
| `zfs snapshot -r tank@jails-$(date +%Y%m%d-%H%M)` | снимок всего дерева |
| `zfs list -t snapshot -r tank` | список снапшотов |
| `zfs list -t snapshot -H -s creation -o name -d 1 -r tank` | только имена, по времени создания |
| `zfs rollback tank/data@имя` | откат; всё, что новее, теряется |
| `zfs clone tank/data@имя tank/клон` | клон из снимка |
| `zfs destroy tank/data@имя` | удалить снимок |
| `zfs diff tank/data@snap1 tank/data@snap2` | что изменилось между снимками |
| `zfs hold protect tank/data@имя` | защитить снимок от удаления |
| `zfs release protect tank/data@имя` | снять защиту |
| `bastille zfs <jail> snapshot before-change` | снимок датасета jail'а |
| `bastille zfs <jail> rollback before-change` | откат jail'а |

Ротация — держать последние N снапшотов:

```sh
zfs list -t snapshot -H -s creation -o name -d 1 -r zroot/tank/jails \
  | grep '@jails-' | head -n -7 | while read -r s; do zfs destroy "$s"; done
```

## Отправка и приём

| Команда | Что делает |
|---|---|
| `zfs send tank/data@snap` | полный поток в stdout |
| `zfs send -i tank/data@prev tank/data@snap` | инкремент от предыдущего снимка |
| `zfs send -R tank@snap` | рекурсивно, со всеми потомками |
| `zfs send -R -I tank@prev tank@snap` | рекурсивный инкремент |
| `zfs receive -F tank/repl` | принять поток с перезаписью |
| `zfs receive -u -F tank/repl` | принять и **не монтировать** |
| `zfs receive -nv tank/repl` | проверить поток без приёма |
| `zfs send tank@snap \| ssh replica` | отправка на другую ноду |
| `zfs send -i prev snap \| ssh replica` | инкремент на другую ноду |

## Ограничения на реплике

| Что | Как задаётся |
|---|---|
| Сервисная учётка | `pw useradd zfs-repl-jails -g zfs-repl-jails -s /bin/sh` (шелл обязателен, не `nologin`) |
| Права на приём | `zfs allow -u zfs-repl-jails compression,mountpoint,mount,create,receive zroot/tank/repl-jails` |
| Принудительная команда | `/etc/ssh/auth_principals/zfs-repl-jails`: `from="172.16.0.5",command="/usr/bin/env /sbin/zfs receive -u -F zroot/tank/repl-jails",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty zfs-repl-jails` |
| Сертификат | подписать на CA с principal `zfs-repl-jails`, положить рядом с ключом |

Три правила, которые повторяются в каждом скрипте репликации:

- после `ssh` **ничего не передаётся** — `force-command` подменяет команду целиком;
- маркер состояния пишется **после** успешной отправки;
- `set -o pipefail` обязателен, иначе ошибка в `zfs send` тонет в конвейере.

## Наш стенд

- Данные: `zfs-replication.sh`, датасет `zroot/tank/data`, реплика `zfs-repl@172.16.0.4`, ключ `/root/.ssh/zfs_repl`, маркер `/var/db/zfs-replication/last-snapshot`, тег снапшотов `repl`.
- Jail'ы: `zfs-replication-jails.sh`, дерево `zroot/tank/jails`, приёмник `zroot/tank/repl-jails`, учётка `zfs-repl-jails`, тег `jails`.
- Приёмник для jail'ов — отдельный датасет: смешивать с `zroot/tank/repl` нельзя, `zfs receive -F` перезапишет цель.
- Снапшот снимается с работающих jail'ов — для `pg` это краш-консистентное состояние, не точка восстановления БД.
- На реплике снапшоты накапливаются: канал умеет только `receive`, чистка — отдельной командой.
