# Шпаргалка: пакеты

Установка, обновление, поиск и чистка.

## Основное

| Команда | Что делает |
|---|---|
| `pkg update` | обновить индекс репозитория |
| `pkg upgrade` | обновить установленные пакеты |
| `pkg install <пакет>` | установить |
| `pkg install -y <пакет>` | без подтверждения |
| `pkg delete <пакет>` | удалить |
| `pkg autoremove` | удалить неиспользуемые зависимости |
| `pkg info <пакет>` | описание и версия пакета |
| `pkg info -a` | все установленные пакеты |
| `pkg info -d <пакет>` | зависимости пакета |
| `pkg info -r <пакет>` | кто зависит от пакета |
| `pkg search <текст>` | поиск в репозитории |
| `pkg list` | список файлов пакета |
| `pkg which <файл>` | какому пакету принадлежит файл |
| `pkg version -v` | установленные версии и доступные обновления |
| `pkg stats` | статистика по пакетам |

## Проверки и обслуживание

| Команда | Что делает |
|---|---|
| `pkg audit -F` | проверить известные уязвимости |
| `pkg check -d -a` | проверить целостность зависимостей |
| `pkg check -s -a` | проверить контрольные суммы файлов |
| `pkg clean -ay` | очистить кэш скачанных пакетов |
| `pkg lock <пакет>` | запретить обновление пакета |
| `pkg unlock <пакет>` | снять запрет |
| `pkg bootstrap -f` | переустановить сам pkg |
| `pkg -r <путь> install <пакет>` | установка в другой корень |

## В jail'е

| Команда | Что делает |
|---|---|
| `bastille pkg <jail> install <пакет>` | установить пакет внутри jail'а |
| `bastille pkg <jail> upgrade` | обновить пакеты в jail'е |
| `bastille cmd <jail> pkg info -a` | список пакетов в jail'е |

## pkgbase на FreeBSD 15

| Команда | Что делает |
|---|---|
| `pkg upgrade` | обновляет и пакеты, и базовую систему |
| `pkg info -a \| grep FreeBSD` | компоненты базовой системы |
| `freebsd-version` | версия ядра и userland |
| `bastille bootstrap --pkgbase 15.1-RELEASE` | релиз jail'ов через pkgbase |

## Наш стенд

- Базовая система управляется через pkg: классический `bastille bootstrap` для jail'ов не подходит, нужен `--pkgbase`.
- Jail `pg`: `postgresql17-server`, `postgresql17-client`, `postgresql17-contrib`.
- Jail `metabase`: пакет `databases/metabase` (тянет OpenJDK 25), Docker не нужен.
- Jail `web`: `nginx`.
- Пакеты ставятся шаблонами Bastillefile (`CMD pkg install -y ...`).
- На ноде: `bastille`, `sshguard`; SSH-сервер — штатный.
