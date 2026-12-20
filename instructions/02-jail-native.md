# Шпаргалка: jail через нативный jail

Без менеджера: как посмотреть, запустить, войти и настроить jail средствами ядра.

## Просмотр

| Команда | Что делает |
|---|---|
| `jls` | список запущенных jail'ов: JID, имя, путь |
| `jls -n` | полные параметры всех jail'ов в виде `name=value` |
| `jls -n -j web` | то же для конкретного jail'а (имя — через `-j`) |
| `jls -j web path` | одно поле: путь к корню jail'а |
| `jls -j web ip4.addr` | адреса jail'а |
| `jls -N` | список jail'ов по именам вместо JID |
| `jls -v -j web` | многострочная сводка по jail'у |
| `sysctl -d security.jail.param` | какие параметры jail вообще существуют |
| `service jail status` | запущенные jail'ы по именам (вызывает `jls -N`) |
| `sysctl kern.features.jail` | поддержка jail в ядре |
| `sysctl kern.features.vimage` | поддержка VNET (нужен для сетевого стека jail'а) |
| `sysctl security.jail.*` | параметры jail-подсистемы |
| `jexec web sysctl -a` | какие sysctl видны внутри jail'а |

## Запуск и остановка

| Команда | Что делает |
|---|---|
| `jail -c name=web path=/jails/web ip4.addr=10.10.10.10/24 command=/bin/sh` | запустить jail с командой |
| `jail -c ... persist` | запустить без команды, держать процессом |
| `jail -r web` | остановить jail |
| `service jail start web` | запуск из `/etc/jail.conf` |
| `service jail stop web` | остановка из конфига |
| `sysrc jail_enable=YES` | автозапуск jail'ов при загрузке |
| `sysrc jail_list="web pg"` | какие jail'ы поднимать |

## Внутрь jail'а

| Команда | Что делает |
|---|---|
| `jexec web /bin/sh` | оболочка внутри jail'а |
| `jexec web ps aux` | процессы jail'а |
| `jexec web ifconfig` | интерфейсы jail'а (свой `lo0`, свой vnet) |
| `jexec web service nginx status` | сервис внутри jail'а |
| `jexec web pkg install nginx` | пакет внутри jail'а |

## Конфигурация

| Где | Что задаёт |
|---|---|
| `/etc/jail.conf` | описание jail'ов: путь, имя, адреса, параметры |
| `/etc/jail.conf.d/<имя>.conf` | отдельный файл на jail (включается из `jail.conf`) |
| `allow.sysvipc=1` | общая память System V — нужна PostgreSQL |
| `mount.procfs=1`, `mount.fdescfs=1` | procfs и fdescfs — нужны JVM |
| `vnet=new` | свой сетевой стек ядра |
| `/etc/devfs.rules` | правила devfs для jail'а |
| `devfs rule -s <номер> show` | показать набор правил |
| `/etc/fstab.<jail>` | что монтировать внутрь jail'а |
| `zfs jail <jail> <датасет>` | отдать датасет jail'у |

## Сеть jail'а (VNET)

| Команда | Что делает |
|---|---|
| `ifconfig epair0 create` | создать пару интерфейсов |
| `ifconfig bridge0 addm epair0a up` | добавить половину пары в мост |
| `ifconfig epair0b vnet web` | отдать вторую половину jail'у |
| `ifconfig epair0a destroy` | удалить пару |
| `sysctl net.inet.ip.forwarding=1` | хост маршрутизирует трафик jail'ов |
| `ifconfig bridge0 inet 10.10.10.1/24 up` | шлюз jail'ов на мосте |

## Наш стенд

- Jail'ы создаются через Bastille (шпаргалка 03), нативные команды нужны для диагностики.
- Мост `bridge0` без физического интерфейса, шлюз `10.10.10.1/24` на самом мосте.
- Трафик jail → интернет маршрутизируется хостом и попадает под PF; трафик jail ↔ jail идёт по L2 и мимо PF.
- PostgreSQL в jail'е `pg` требует `allow.sysvipc`, Metabase — `mount.procfs` и `mount.fdescfs`.
- Изоляции между jail'ами в одном мосту нет: доступ к БД держится на `pg_hba.conf` и пароле.
