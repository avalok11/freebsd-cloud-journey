# Шпаргалка: сервисы и автозапуск

Управление сервисами, переменные rc.conf, логи.

## Сервисы

| Команда | Что делает |
|---|---|
| `service <имя> status` | состояние сервиса |
| `service <имя> start` / `stop` / `restart` | запуск, остановка, перезапуск |
| `service <имя> reload` | перечитать конфиг без остановки |
| `service <имя> oneshot` | выполнить одноразово |
| `service -l` | список всех rc-скриптов |
| `service -e` | какие сервисы включены в автозапуск |
| `service jail start web` | запустить jail из `/etc/jail.conf` |
| `service sshd reload` | перечитать конфиг sshd |
| `service postgresql initdb` | инициализировать кластер БД |
| `bastille cmd <jail> service <имя> status` | сервис внутри jail'а |

## Переменные rc.conf

| Команда | Что делает |
|---|---|
| `sysrc <имя>=<значение>` | записать переменную в `/etc/rc.conf` |
| `sysrc -a` | все переменные |
| `sysrc -n <имя>` | только значение |
| `sysrc -d <имя>` | описание переменной |
| `sysrc -f /etc/rc.conf.local <имя>=<значение>` | запись в другой файл |
| `sysrc -x <имя>` | удалить переменную |
| `/etc/rc.conf` | основной файл настроек |
| `/etc/rc.conf.d/` | дополнительные файлы |
| `/etc/defaults/rc.conf` | значения по умолчанию (не править) |

Важно: `sysrc` пишет в `/etc/rc.conf`. Bastille читает только свой
`/usr/local/etc/bastille/bastille.conf` — для `bastille_network_gateway` нужен `sed`.

## Логи

| Команда | Что делает |
|---|---|
| `tail -f /var/log/messages` | системный лог в реальном времени |
| `tail -n 50 /var/log/auth.log` | последние строки лога авторизации |
| `grep -i ssh /var/log/auth.log` | поиск по логу |
| `less /var/log/messages` | просмотр с поиском (`/`) |
| `dmesg` | буфер сообщений ядра |
| `dmesg -a` | буфер + системный лог |
| `logger "текст"` | записать строку в системный лог |
| `newsyslog` | ротация логов по `/etc/newsyslog.conf` |
| `bastille cmd <jail> tail -f /var/log/nginx/access.log` | лог сервиса внутри jail'а |

## Наш стенд

- На ноде включены: `sshd`, `ntpd`, `pf`, `sshguard`, `zfs`, `bastille`.
- В jail'ах: `nginx` (`web`), `postgresql` (`pg`), `metabase` (`metabase`).
- Мост и шлюз jail'ов поднимаются через `cloned_interfaces` и `ifconfig_bridge0` в `rc.conf`.
- Логи jail'ов лежат внутри jail'а: `/var/log/nginx/`, `/var/db/postgres/data17/log/`.
- Логи Bastille — `/var/log/bastille/`, консольные логи jail'ов — там же.
