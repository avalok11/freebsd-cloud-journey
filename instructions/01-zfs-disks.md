# Шпаргалка: диски, пулы, датасеты

ZFS, таблица разделов и диски: посмотреть, создать, изменить, удалить.

## Пулы

| Команда | Что делает |
|---|---|
| `zpool status` | состояние пулов, ошибки, ход scrub |
| `zpool status -v` | то же + список проблемных файлов |
| `zpool list -v` | пулы, размер, занято, состав vdev |
| `zpool scrub zroot` | проверка целостности (медленно, идёт в фоне) |
| `zpool create tank mirror da0 da1` | создать пул-зеркало |
| `zpool create tank da0` | пул на одном диске (stripe) |
| `zpool import` | какие пулы видны, но не подключены |
| `zpool import -f tank` | подключить пул принудительно |
| `zpool export tank` | отключить пул без удаления данных |
| `zpool destroy tank` | **уничтожить пул** — данные теряются |
| `zpool get all zroot` | свойства пула |
| `zpool set autotrim=on zroot` | изменить свойство пула |
| `zpool history` | журнал операций с пулами |
| `zpool upgrade zroot` | обновить флаги пула до текущей версии |

## Датасеты

| Команда | Что делает |
|---|---|
| `zfs list -o name,used,avail,refer,mountpoint` | список датасетов с размерами |
| `zfs list -t snapshot -r tank` | снапшоты дерева |
| `zfs create -o mountpoint=/data tank/data` | создать датасет |
| `zfs destroy tank/data` | удалить датасет |
| `zfs rename tank/data tank/data2` | переименовать |
| `zfs set compression=lz4 tank/data` | задать свойство |
| `zfs get -r compression tank` | свойства рекурсивно |
| `zfs get -s local -r all tank` | только локально заданные свойства |
| `zfs mount tank/data` / `zfs unmount tank/data` | монтаж и размонтаж |
| `zfs inherit compression tank/data` | вернуть свойство от родителя |
| `zfs snapshot tank/data@имя` | снимок (мгновенно) |
| `zfs rollback tank/data@имя` | откат к снимку; всё новее теряется |
| `zfs clone tank/data@имя tank/клон` | клон из снимка |
| `zfs destroy tank/data@имя` | удалить снимок |
| `zfs allow -u user create,mount,receive tank` | делегировать права пользователю |
| `zfs allow -l tank` | показать выданные права |
| `zfs jail web zroot/tank/jails/jails/web` | отдать датасет jail'у |
| `zfs send` / `zfs receive` | перенос между хостами — см. шпаргалку 12 |

## Диски и разделы

| Команда | Что делает |
|---|---|
| `geom disk list` | диски, модели, серийники, размер |
| `camcontrol devlist` | список устройств |
| `gpart show` | таблица разделов |
| `gpart show -p` | то же с путями устройств |
| `gpart create -s GPT da0` | создать таблицу GPT |
| `gpart add -t freebsd-ufs -a 1M da0` | добавить раздел |
| `gpart delete -i 1 da0` | удалить раздел |
| `gpart destroy da0` | снести таблицу разделов |
| `newfs -U /dev/da0p2` | создать UFS с softupdates |
| `mount /dev/da0p2 /mnt` | смонтировать UFS |
| `dd if=/dev/zero of=/dev/da0 bs=1m count=10` | затереть начало диска (осторожно) |
| `dd if=image.img of=/dev/da0 bs=1m status=progress` | записать образ на диск |
| `dd if=/dev/da0 of=backup.img bs=1m` | снять образ диска |
| `smartctl -a /dev/da0` | SMART-статус (нужен пакет) |

## Наш стенд

- Пул `zroot` пришёл с образом Selectel — `zpool create` не выполнялся, один диск `da0`, stripe.
- Данные: `zroot/tank/data` (снапшоты `repl-1..repl-6`), логи и служебное — `zroot/tank/logs`, `zroot/tank/repl`, `zroot/tank/secure`.
- Jail'ы: префикс `zroot/tank/jails`, путь к jail'у — `zroot/tank/jails/jails/<имя>` (двойное «jails» — осознанно).
- Реплика на `fbsd-2-sel` принимает в `zroot/tank/repl`.
- ARC ограничен 2 ГБ — см. шпаргалку 07.
