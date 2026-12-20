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
| `bastille clone` | клон jail'а — см. раздел «Клонирование jail'ов» |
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

## Обновление jail'ов

| Команда | Что делает |
|---|---|
| `bastille update 15.1-RELEASE` | патчи релиза; обновляет **все thin-jail** на этом релизе |
| `bastille update web` | патчи thick/clone jail'а; jail должен быть **запущен** |
| `bastille update -a web` / `-f` | `-a` — сам запустить jail; `-f` — продолжить `fetch` после сбоя |
| `bastille bootstrap [--pkgbase] 15.2-RELEASE` | новый релиз должен существовать **до** upgrade |
| `bastille upgrade web 15.2-RELEASE` | переход на другой релиз; thin — при **остановленном** jail'е |
| `bastille upgrade web install` | только не-pkgbase: `install` → restart → `install` |
| `bastille etcupdate web` | обновить `/etc` внутри jail'а после upgrade |

Правила:
- `update` — патчи внутри релиза, `upgrade` — переход на другой релиз; patch level выбрать нельзя (всегда последний в ветке).
- Thin-jail по имени **не** обновляется — только через имя релиза; thick/clone — наоборот, по имени jail'а и при запущенном jail'е.
- pkgbase-jail обновляется через `pkg` (репозиторий `FreeBSD-base-release-<minor>`); `freebsd-update` к нему неприменим.
- Ядро хоста не должно быть старше userland jail'а: сначала хост, потом jail'ы.

## Клонирование jail'ов

Форма: `bastille clone [опции] TARGET NEW_NAME IP` — **ровно три позиционных аргумента**, интерфейс не передаётся (наследуется из `jail.conf` исходного jail'а). Четвёртый аргумент → `usage` и выход.

| Команда | Что делает |
|---|---|
| `bastille clone -a www1 www2 192.168.67.11` | остановить (если запущен) → клонировать → запустить **TARGET и NEWNAME** |
| `bastille clone -l www1 www2 192.168.67.11` | клон **запущенного** jail'а (только ZFS); TARGET не трогается, запускается только NEWNAME |
| `bastille clone www1 www2 192.168.67.11` | TARGET должен быть остановлен заранее; после клона не запускается ничего |
| `bastille list` | оба jail'а запущены (для `-a`) |
| `bastille cmd www2 freebsd-version` | версия внутри клона |
| `bastille cmd www2 ping -c2 192.168.67.2` | сеть клона |
| `zfs list -o name,type,origin,used,refer -r zroot/bastille/jails/www2` | у клона **нет** `origin` |
| `bastille destroy www2` | удалить клон |

Как устроено (ZFS): `zfs snapshot -r <jail>@bastille_clone_<дата>` → два `zfs send | zfs recv` (сам jail-датасет и вложенный `root`, без `--replicate` — он не работает с зашифрованными датасетами) → `zfs destroy` временных снапшотов на источнике и приёмнике. Без ZFS — просто `cp -a` каталога jail'а, `-l` недоступен.

Правила:
- Это **не** `zfs clone`: клон независим, `origin` отсутствует, блоки не шарятся, места занимает полный объём. Твои готовые снапшоты `bastille clone` не использует — только свой одноразовый.
- `-a` поднимает TARGET **безусловно**, даже если он был остановлен до команды.
- `-a` и `-l` несовместимы; `-l` требует запущенный jail, `-a` — ZFS не требует.
- Имя jail'а не может содержать точку, поэтому hostname клона станет `www2`, а не `www2.lab.local`; FQDN задаётся отдельно: `bastille config www2 set host.hostname www2.lab.local`.
- IP обязателен, если у исходного jail'а задан `ip4.addr`/`ip6.addr`; статический MAC перегенерируется, epair/netgraph-интерфейсы переименовываются.
- Клон thin-jail'а остаётся thin и делит общий релиз из `fstab` — обновляется вместе с ним через `bastille update <RELEASE>`.
- При ошибке клонирования Bastille сам делает `bastille destroy -fay NEWNAME` и выходит с ошибкой.

## Наш стенд

- Bastille 1.4.4, `bastille_zfs_enable=YES`, `bastille_zfs_zpool=zroot`, `bastille_zfs_prefix=tank/jails`.
- Jail'ы: `web` 10.10.10.10, `pg` 10.10.10.20, `metabase` 10.10.10.21; мост `bridge0`, шлюз `10.10.10.1`.
- Шаблоны в репозитории: `docs/phase-2/templates/{web,pg,metabase}`; на ноде — `/usr/local/bastille/templates/`.
- Секреты в шаблонах — плейсхолдеры, реальные значения передаются через `--arg`.
- Шаблон `pg` не идемпотентен по `CREATE ROLE` / `CREATE DATABASE`: повторное применение упадёт.
- `bastille zfs <jail> snapshot` — верная форма снапшота (не `bastille snapshot`).
