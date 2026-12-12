# День 5 — Bastillefile: шаблон типового веб-сервиса

**Дата:** 2026-11-28 · **Статус:** выполнен

## Контекст

Сервис должен описываться файлом, а не ручными командами: шаблон применяется
к любому jail'у и даёт тот же результат, что и ручная настройка Дня 4.

Технологии дня: Bastillefile (шаблон, а не TOML-манифест), `bastille template`,
`bastille limits` (rctl), `CP` + `RENDER`.


Обычный `bastille create` — это разовая команда. **Bastillefile** — файл,
описывающий сервис целиком, из которого jail настраивается воспроизводимо.

> **Формат важнее, чем кажется.** Bastillefile в Bastille — **не TOML-манифест**.
> Проверено по исходникам: ни в 1.4.4, ни в master нет ни парсера TOML, ни флага
> `-f` у `bastille create`. Bastillefile — это **файл шаблона** со списком команд,
> и применяется он через `bastille template`.

Механика (`usr/local/share/bastille/template.sh`): каждая строка файла
превращается в вызов `bastille <команда> <jail> <аргументы>`. Пустые строки и
строки с `#` отбрасываются, `\` в конце строки — перенос строки.

```
# типовой веб-сервис: nginx в VNET-jail
PKG nginx
SERVICE nginx on
LIMITS add memoryuse 512M
```

Шаблоны лежат в `${bastille_templatesdir}` = `/usr/local/bastille/templates`,
применение — `bastille template <jail> <путь-к-шаблону>`, jail должен быть
запущен. Полный список команд — в разделе «Шаги» этого файла.

Значение: **один и тот же шаблон работает на arm64 и amd64** — настройка сервиса
не зависит от архитектуры, меняется только пакет в разделе `packages`. Это ровно
то, что мы проверяем на Дне 11.


## Шаги


**Цель:** описать сервис декларативно — файлом `Bastillefile` в каталоге шаблона, —
применить его к jail'у и получить тот же результат, что и ручная настройка из Дня 4.
Второй вопрос дня: что относится к сервису, а что — к хосту.

### Шаг 1. Разобраться в формате

**Уточнение, которое меняет план дня.** Bastillefile в Bastille — **не
TOML-манифест**. Проверено по исходникам: ни в 1.4.4, ни в master нет ни парсера
TOML, ни флага `-f` у `bastille create`. Bastillefile — это **файл шаблона** со
списком команд, применяется через `bastille template`.

Механика (`usr/local/share/bastille/template.sh`): каждая строка файла
превращается в вызов `bastille <команда> <jail> <аргументы>`. Пустые строки и
строки с `#` отбрасываются, `\` в конце строки — перенос.

| Команда | Что делает |
|---|---|
| `ARG имя[=значение]` | аргумент шаблона; значение приходит из `--arg имя=значение` |
| `INCLUDE шаблон --arg X=Y` | включить другой шаблон |
| `PKG пакет...` | `bastille pkg -y <jail> install ...` |
| `HPKG` | то же с `-H` (без проверки хэшей) |
| `SERVICE имя on\|off` | включить/выключить сервис в jail'е |
| `SYSRC переменная=значение` | записать в `/etc/rc.conf` jail'а |
| `CP src dst` / `COPY` | скопировать файл в jail |
| `OVERLAY src` | скопировать содержимое каталога в `/` jail'а |
| `MOUNT src dst` / `FSTAB` | примонтировать в jail |
| `RDR ...` | правило проброса порта |
| `LIMITS ...` | лимиты rctl |
| `CMD ...` | выполнить команду в jail'е |
| `CONFIG set <параметр> <значение>` | `bastille config <jail> set ...` — параметры jail'а (например, `allow.sysvipc` для PostgreSQL) |
| `RESTART` | `bastille restart <jail>` — пересоздать jail, чтобы применились права и лимиты |
| `TAG/TAGS ...` | теги |
| `RENDER файл` | подставить аргументы в файлы шаблона |
| `LIF/LINEINFILE ...` | правка строки в файле |

Шаблоны лежат в `${bastille_templatesdir}` = `/usr/local/bastille/templates`
(датасет `zroot/tank/jails/templates`). Применение — `bastille template <jail>
<путь-к-шаблону>`, jail должен быть **запущен**.

### Шаг 2. Шаблон сервиса — и три корректировки

Файл в репозитории — [`templates/web/Bastillefile`](./templates/web/Bastillefile).
Первый вариант шаблона не отработал и был поправлен по фактическому выводу на ноде.

**Было (первый вариант шаблона):**

```
PKG nginx
SERVICE nginx on
LIMITS add memoryuse 512M
LIMITS add nproc 64
```

**Стало (отработало):**

```
# --- Пакеты внутри jail'а ---
CMD pkg install -y nginx

# --- Автозапуск сервиса ---
SYSRC nginx_enable="YES"
CMD service nginx start

# --- Лимиты ресурсов ---
LIMITS add memoryuse 512M
LIMITS add maxproc 64
```

Разбор правок:

| Было | Стало | Почему |
|---|---|---|
| `PKG nginx` | `CMD pkg install -y nginx` | отработала форма `CMD`: она разворачивается в `bastille cmd <jail> sh -c '...'` и выполняет команду **в jail'е как есть**, с выводом в лог шаблона |
| `SERVICE nginx on` | `SYSRC nginx_enable="YES"` + `CMD service nginx start` | два явных шага вместо одного: сначала включение в `rc.conf` jail'а, затем старст. Так видно оба действия по отдельности — и включение переживает перезапуск jail'а |
| `LIMITS add nproc 64` | `LIMITS add maxproc 64` | имя rctl-правила — **`maxproc`**, не `nproc`. Подтверждено выводом `bastille limits web list`: `jail:web:maxproc:deny=64/jail` |

### Шаг 3. Применение шаблона

```sh
sudo mkdir -p /usr/local/bastille/templates/web
sudo cp /tmp/Bastillefile /usr/local/bastille/templates/web/
sudo bastille template web /usr/local/bastille/templates/web
```

> **Ожидаемый побочный эффект:** применение `LIMITS` **перезапускает jail** —
> rctl-правила применяются только к пересозданному jail'у. На пару секунд рвётся
> и `rdr`-проброс 80/tcp, и состояния PF. Это нормально: правило лимитов не
> может примениться «на лету».

### Шаг 4. Проверка результата

```
$ sudo bastille cmd web service nginx status
[web]:
nginx is running as pid 2354.

$ sudo bastille cmd web sysrc nginx_enable
[web]:
nginx_enable: YES

$ sudo bastille limits web list
[web]:
-------------
[RCTL Limits]
jail:web:memoryuse:deny=512M/jail
jail:web:maxproc:deny=64/jail

$ sudo bastille list
 JID  Name Boot  Prio  State  Type   IP Address   Published Ports  Release          Tags
 1    web  on    99    Up     thin   10.10.10.10  -                15.1-RELEASE-p6  -
```

Что подтверждено:

- nginx запущен, `nginx_enable=YES` — автозапуск в jail'е задан;
- **лимиты применились**: `memoryuse 512M` и `maxproc 64` видны в rctl-правилах;
- jail остался `Up` с тем же адресом `10.10.10.10` (JID сменился на 1 — после
  перезапуска jail получил новый идентификатор).

### Шаг 5. Проверка «с нуля» на втором jail'е

Главная проверка дня: тот же шаблон должен настроить **другой** jail без ручных
команд.

```sh
sudo bastille create -B --gateway 10.10.10.1 web2 15.1-RELEASE 10.10.10.11/24 bridge0
sudo bastille template web2 /usr/local/bastille/templates/web
```

```
$ sudo bastille cmd web2 service nginx status
[web2]:
nginx is running as pid 21073.

$ sudo bastille cmd web2 sockstat -4 -l | grep 80
[web2]:
www  nginx      21074  6 tcp4  *:80                  *:*
root nginx      21073  6 tcp4  *:80                  *:*
```

Значит, шаблон **воспроизводит** сервис: тот же файл, тот же результат, без
единой ручной команды по настройке.

`web2` наружу не публикуется — в `pf.conf` `rdr` указывает на `10.10.10.10`.
Отдельные PF-правила для него не нужны: разрешение
`pass in on bridge0 from 10.10.10.0/24 ...` покрывает всю подсеть.

### Шаг 6. Разделение «сервис vs хост»

Главный вывод дня: **шаблон описывает jail, а не ноду**.

| Относится к сервису (живёт в Bastillefile) | Относится к хосту (настраивается на ноде) |
|---|---|
| Пакеты внутри jail'а | Адресация jail'а: IP, шлюз, VNET-мост |
| Автозапуск сервисов (`SYSRC`, `CMD service`) | PF: NAT, `rdr`, правила изоляции jail→jail |
| Лимиты ресурсов (`LIMITS`) | Форвардинг: `net.inet.ip.forwarding` |
| `sysrc` jail'а (внутри jail'а) | `bastille.conf`: ZFS-префикс, шлюз jail'ов |
| Файлы конфигурации сервиса (`CP`, `OVERLAY`) | `rc.conf`: `cloned_interfaces`, `ifconfig_bridge0` |
| Точки монтирования внутри jail'а | `devfs.rules` (`bastille setup vnet`) |

Отсюда следствие для Фазы 4 (Ansible): роль раскладывает **два** слоя —
хостовые параметры через Ansible и шаблоны Bastille через `bastille template`.
Смешивать их в одном файле нельзя.

### Шаг 7. Артефакты

- `docs/phase-2/templates/web/Bastillefile` — шаблон в репозитории;
- `/usr/local/bastille/templates/web/Bastillefile` — на ноде;
- `sudo bastille limits web list` — подтверждение, что лимиты применились.


## Артефакты

- [`templates/web/Bastillefile`](./templates/web/Bastillefile)
- Второй jail `web2` для проверки «с нуля» (удалён 2026-12-06 как мусор)

## Приёмка (тестирование)

- [x] Шаблон применён к jail'у `web` и даёт тот же результат, что ручная настройка
- [x] Шаблон проверен «с нуля» на втором jail'е `web2`
- [x] Лимиты применились: `sudo bastille limits web list`
- [x] Разделено, что относится к сервису, а что — к хосту
