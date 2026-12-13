# Шпаргалка: jail через Bastille

Менеджер jail'ов: создание, шаблоны, лимиты, снапшоты.

## Jail'ы

| Команда | Что делает |
|---|---|
| `bastille list` | список jail'ов (нужен root) |
| `bastille list releases` | релизы; показывает patch-level, а не имя каталога |
| `bastille create -B --gateway 10.10.10.1 web 15.1-RELEASE 10.10.10.10/24 bridge0` | создать VNET-jail; **опции только до позиционных аргументов** |
| `bastille start web` / `stop` / `restart` | управление jail'ом |
| `bastille destroy web` | удалить jail (спросит подтверждение) |
| `bastille destroy -f web` | удалить без вопроса |
| `bastille console web` | консоль jail'а |
| `bastille cmd web <команда>` | выполнить команду внутри jail'а |
| `bastille cmd web sysrc nginx_enable=YES` | настройка rc.conf внутри jail'а |
| `bastille pkg web install nginx` | пакет внутри jail'а |
| `bastille cp web /host/файл /jail/путь` | скопировать файл с хоста в jail |
| `bastille export web` / `bastille import` | выгрузка и загрузка jail'а |

## Шаблоны

| Команда | Что делает |
|---|---|
| `bastille template web /usr/local/bastille/templates/web` | применить шаблон к jail'у |
| `bastille template web ... --arg PG_PASSWORD='...'` | передать аргумент в шаблон |
| `bastille template web ... -a` | автостарт jail'а на время применения |
| `Bastillefile` | файл шаблона: список команд, **не** TOML |
| `ARG NAME=value` | аргумент шаблона |
| `CMD <команда>` | выполнить команду в jail'е |
| `CP файл /путь` | скопировать файл как есть, без подстановки |
| `RENDER /путь` | подставить `${ARG}` в уже скопированный файл |
| `SYSRC nginx_enable="YES"` | запись в rc.conf jail'а |
| `CONFIG set allow.sysvipc 1` | параметр jail'а |
| `RESTART` | перезапуск jail'а |
| `LIMITS add memoryuse 4G` | лимит ресурсов |

## Лимиты и ZFS

| Команда | Что делает |
|---|---|
| `bastille limits web list` | текущие лимиты jail'а |
| `bastille limits web add memoryuse 4G` | потолок памяти (мягкий) |
| `bastille limits web add maxproc 256` | число процессов (имя rctl-правила — `maxproc`) |
| `bastille zfs web snapshot before-change` | снапшот датасета jail'а |
| `bastille zfs web rollback before-change` | откат jail'а к снапшоту |
| `bastille clone web web-clone` | клон jail'а |
| `bastille config web set allow.sysvipc 1` | параметр jail'а |

## Установка и setup

| Команда | Что делает |
|---|---|
| `pkg install bastille` | установка |
| `bastille bootstrap --pkgbase 15.1-RELEASE` | релиз jail'ов на FreeBSD 15 |
| `bastille setup storage` | только пишет параметры ZFS в конфиг |
| `bastille setup loopback` | клонирует `lo1` → `bastille0` |
| `bastille setup vnet` | ставит `jib` и правила devfs |
| `bastille setup firewall` | **не запускать**: вставляет свой блок в начало `pf.conf` |
| `bastille rdr web 443 3000` | **не работает** для VNET-jail'ов — правило пишем руками |

## Наш стенд

- Bastille 1.4.4, `bastille_zfs_enable=YES`, `bastille_zfs_zpool=zroot`, `bastille_zfs_prefix=tank/jails`.
- Jail'ы: `web` 10.10.10.10, `pg` 10.10.10.20, `metabase` 10.10.10.21; мост `bridge0`, шлюз `10.10.10.1`.
- Шаблоны в репозитории: `docs/phase-2/templates/{web,pg,metabase}`; на ноде — `/usr/local/bastille/templates/`.
- Секреты в шаблонах — плейсхолдеры, реальные значения передаются через `--arg`.
- Шаблон `pg` не идемпотентен по `CREATE ROLE` / `CREATE DATABASE`: повторное применение упадёт.
- `bastille zfs <jail> snapshot` — верная форма снапшота (не `bastille snapshot`).
