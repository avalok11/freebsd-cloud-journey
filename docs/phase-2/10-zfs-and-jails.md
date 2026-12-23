# День 10 — Изоляция, снапшоты и клоны

**Статус:** в работе · шаги подготовлены, проверка — по чек-листу в конце файла.

## Контекст

Jail — это ZFS-датасет, поэтому снапшоты, клоны и миграция jail'а между
хостами достаются почти бесплатно. День проверяет это на практике.

Технологии дня: `zfs snapshot`/`rollback`/`clone`, `zfs send`/`receive`,
`zfs jail`, `bastille zfs`, `bastille clone`.


**Цель:** понять, что даёт размещение jail'а в ZFS-датасете и как из уже
сделанного в Фазе 1 получается миграция jail'а между хостами.

**Ключевой тезис.** Обычно jail — это каталог с файлами, снапшот которого требует
копирования. Jail в ZFS-датасете — это датасет, снапшот которого **мгновенный**,
потому что это CoW на уровне блоков. Плюс к этому работает уже настроенная в Фазе 1
машина `zfs send`/`zfs receive`.

### Jail = ZFS-датасет

```
zroot/tank/jails/releases/15.1-RELEASE     ← эталон
zroot/tank/jails/web                       ← jail (датасет)
zroot/tank/jails/web/root                  ← корень jail'а (точка монтирования)
zroot/tank/jails/web/root/usr              ← файловая система jail'а
```

Корень jail'а — датасет с `mountpoint` в `/usr/local/jail/<name>/root` (или там,
где задано в `bastille.conf`). Снапшот датасета = снапшот jail'а.

### Что это даёт

#### 1. Мгновенный снапшот работающего jail'а

```sh
bastille zfs web snapshot before-change
```

Это `zfs snapshot` под капотом. Снапшот **атомарен** — он фиксирует согласованное
состояние всех блоков, даже если в момент снапшота сервис пишет файлы. Сравните с
Docker: там для этого нужен `docker commit`, который сначала останавливает
контейнер, потом копирует слои. Или `docker export` — тоже копирование.

Отсюда прямое применение: **откат изменений в jail'е — это `zfs rollback`**, та же
команда, что мы отрабатывали в Фазе 1 на `zroot/tank/data`.

```sh
bastille zfs web rollback before-change
```

#### 2. Мгновенный клон

```sh
bastille clone web web-clone
```

Это `zfs clone` — клон снапшота. Занимает секунды, места почти не жрёт (CoW).
Клон и оригинал работают **одновременно** и независимо — но это два независимых
датасета, а не форк процесса. Поменять hostname в клоне и поднять оба — валидный
сценарий, именно его мы будем проверять на Дне 10 (Неделя 3).

#### 3. Миграция jail'а между хостами

Вот здесь Фаза 1 окупается напрямую. Jail — это датасет. Значит:

```sh
# на исходном хосте
zfs snapshot zroot/tank/jails/web@for-migration
zfs send zroot/tank/jails/web@for-migration \
  | ssh zfs-repl@<target> 'zfs receive zroot/tank/jails/web'
```

Это **тот же механизм**, который мы строили для репликации данных в Фазе 1: сервисная
учётка `zfs-repl`, `force-command` с `zfs receive`, `from=`-ограничение, `zfs allow`
вместо sudo. Всё то же самое, только в потоке едет не пользовательский датасет, а
rootfs jail'а.

Что нужно доработать для этого сценария (в Фазе 2 не делаем, но фиксируем):
- jail на целевой ноде должен быть создан заранее — `zfs receive` создаст датасет,
  но не создаст jail'а
- `zfs allow` на replica сейчас разрешает операции только с `zroot/tank/repl` —
  для приёма jail'а понадобится ещё один датасет в списке разрешений
- `from="172.16.0.2"` останется тем же — master как источник миграции

Это хорошая иллюстрация: ограничение доступа, настроенное в Фазе 1, **переиспользуется
для новой задачи без изменений** — меняется только имя датасета-приёмника.

#### 4. Квотирование и учёт места

Jail-датасет — обычный датасет, значит работают:

```sh
zfs set quota=1G zroot/tank/jails/web
zfs set reservation=512M zroot/tank/jails/web
```

На нашем стенде (28 ГБ на `zroot`, из них занято под систему и под `tank/*`) квота
на каждый jail — обязательная гигиена, иначе один сервис съест пул.

#### 5. Сжатие и atime

Наши `compression=lz4` и `atime=off` на `zroot/tank` наследуются в jail-датасеты
(свойства ZFS наследуются от родителя). Текстовые файлы внутри jail'а будут
сжиматься — для конфигов и логов это бесплатная экономия.

### Делегирование датасетов внутрь jail'а

Отдельная механизм, не путать с «jail лежит в датасете».

`zfs jail` / `zfs unjail` позволяют **отдать** jail'у целое поддерево датасетов:

```sh
zfs create zroot/tank/jails/web/data
zfs set jailed=on zroot/tank/jails/web/data
zfs jail web zroot/tank/jails/web/data
```

После этого jail администратор может внутри себя монтировать, создавать дочерние
датасеты, делать снапшоты — но **только в пределах отданного поддерева**.

Условия:

| Параметр jail'а | Значение | Зачем |
|---|---|---|
| `allow.mount` | `1` | разрешить монтирование |
| `allow.mount.zfs` | `1` | разрешить операции ZFS внутри |
| `enforce_statfs` | `< 2` | иначе jail увидит статистику всех датасетов пула |

Зачем это: у jail'а появляется **своё хранилище** с квотами и снапшотами, без
права на весь пул. Для сценария «PostgreSQL в отдельном jail'е с своим
квотированным хранилищем» — ровно то, что нужно.

### Сравнение с Docker

| | Jail в ZFS | Docker |
|---|---|---|
| Форма «образа» | датасет (clone из релиза) | tarball слоёв |
| Снапшот состояния | `zfs snapshot` — мгновенно, атомарно | `docker commit` — копирование, с остановкой |
| Клон | `zfs clone` — CoW, почти без места | `docker commit` + push/pull — копирование |
| Квота на контейнер | `zfs set quota` на датасет | `--storage-opt size=` (thin pool) |
| Миграция на другую ноду | `zfs send/receive` — тот же поток, та же учётка | registry + pull |
| Слои | нет, только CoW | да, слои с diff'ами |

Принципиальная разница: Docker экономит место за счёт **разделяемых слоёв** и
расплачивается за это невозможностью мгновенного снапшота состояния. ZFS
экономит место за счёт **CoW** — и снапшот, и клон бесплатны.

### Практика: что проверим

```sh
# jail — датасет?
zfs list -o name,used,refer,mountpoint zroot/tank/jails

# снапшот jail'а
bastille zfs web snapshot before-change
zfs list -t snapshot -r zroot/tank/jails

# откат: изменить файл в jail'е, откатить снапшот, убедиться
bastille cmd web sh -c 'echo changed > /root/inside-jail.txt'
bastille cmd web cat /root/inside-jail.txt
bastille zfs web rollback before-change
bastille cmd web cat /root/inside-jail.txt     # файла нет — откат сработал

# клон: два jail'а одновременно
bastille clone web web-clone
bastille start web-clone
```

### Вывод

Размещение jail'а в ZFS — не «для красоты», а ради трёх вещей: мгновенного
снапшота, мгновенного клона и переноса jail'а между хостами тем же инструментом,
который в Фазе 1 уже настроен и проверен. Наш выбор FreeBSD+ZFS+Bastille даёт
всё это из коробки, а Docker на Linux за каждый из этих пунктов предлагает
компромисс.

Дальше — День 11 (переносимость arm64 ↔ amd64); план — в [`README.md`](./README.md) фазы.


## Шаги

### Шаг 1. Решить, что именно уезжает на реплику

**Решение (2026-12-23): реплицируем всё дерево `zroot/tank/jails` со всеми jail'ами.**

Jail'ы лежат в `zroot/tank/jails/jails/<имя>`, релизы — в
`zroot/tank/jails/releases`. Отдельные датасеты (в том числе `pg` с базой)
входят в дерево, поэтому один `zfs snapshot -r` и один поток `zfs send -R`
забирают всё.

**Решение (2026-12-23): принимаем на `fbsd-2-sel`, отдельный приёмник и отдельная учётка.**

Существующий `force-command` на реплике жёстко привязан к `zroot/tank/repl`
(данные Фазы 1). Смешивать туда jail'ы нельзя: `zfs receive -F` перезапишет
целевой датасет. Поэтому приёмник отдельный — `zroot/tank/repl-jails`, и
сервисная учётка тоже отдельная — `zfs-repl-jails` (шаг 2).

Осталось подтвердить:

- **Монтировать или нет.** На реплике jail'ы не нужны запущенными, поэтому
  принимаем с `-u` (не монтировать) — иначе приёмник попытается смонтировать
  `/usr/local/bastille/jails/<имя>` на реплике. Этот вариант уже заложен в
  шагах: `force-command` в шаге 2 принимает поток с `-u -F`.

### Шаг 2. На реплике `fbsd-2-sel`: датасет, учётка, права

```sh
sudo zfs create -o mountpoint=none zroot/tank/repl-jails

sudo pw groupadd zfs-repl-jails
sudo pw useradd zfs-repl-jails -g zfs-repl-jails -d /home/zfs-repl-jails -s /bin/sh \
     -c "ZFS replication: jails"

sudo zfs allow -u zfs-repl-jails compression,mountpoint,mount,create,receive zroot/tank/repl-jails
```

`/etc/ssh/auth_principals/zfs-repl-jails`:

```
from="172.16.0.5",command="/usr/bin/env /sbin/zfs receive -u -F zroot/tank/repl-jails",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty zfs-repl-jails
```

```sh
sudo chmod 755 /etc/ssh/auth_principals
sudo chmod 644 /etc/ssh/auth_principals/zfs-repl-jails
sudo chown root:wheel /etc/ssh/auth_principals/zfs-repl-jails
```

Шелл — именно `/bin/sh`, а не `nologin`: `force-command` выполняется через
login-shell пользователя.

### Шаг 3. Ключ и сертификат

Ключ `zfs_repl` не переиспользуем — у него другой principal. На master'е:

```sh
sudo ssh-keygen -t ed25519 -f /root/.ssh/zfs_repl_jails -N "" -C "zfs-repl-jails@fbsd-3-sel"
sudo cat /root/.ssh/zfs_repl_jails.pub
```

На CA подписываем с principal `zfs-repl-jails`:

```sh
sudo /usr/local/sshca/scripts/sign-user-cert.sh /tmp/zfs_repl_jails.pub zfs-repl-jails +52w zfs_repl_jails
```

Сертификат кладём **рядом с приватным ключом** — `/root/.ssh/zfs_repl_jails-cert.pub`:
клиент ищет его по шаблону `<имя_ключа>-cert.pub`, иначе предъявит «голый»
публичный ключ, а `authorized_keys` у учётки намеренно нет.

### Шаг 4. Скрипт на master'е

`/usr/local/sbin/jails-replication.sh` — по образцу
[`../phase-1/zfs-replication.sh`](../phase-1/zfs-replication.sh); отличия только в
датасете, теге снапшотов и приёмнике:

```sh
#!/bin/sh
set -eu
set -o pipefail

DATASET="zroot/tank/jails"
REPLICA="zfs-repl-jails@172.16.0.4"
KEY="/root/.ssh/zfs_repl_jails"
SNAP_TAG="jails"
STATE="/var/db/zfs-replication/last-snapshot-jails"
STAMP=$(date +%Y%m%d-%H%M)

umask 077

# 1. снимок всего дерева jail'ов
zfs snapshot -r "${DATASET}@${SNAP_TAG}-${STAMP}"
LATEST="${DATASET}@${SNAP_TAG}-${STAMP}"

# 2. отправка: полная или инкрементальная
if [ -f "$STATE" ] && zfs list -t snapshot -H -o name "$(cat "$STATE")" >/dev/null 2>&1; then
    PREV=$(cat "$STATE")
    zfs send -R -I "$PREV" "$LATEST" | ssh -i "$KEY" -o BatchMode=yes "$REPLICA"
else
    zfs send -R "$LATEST" | ssh -i "$KEY" -o BatchMode=yes "$REPLICA"
fi

# 3. маркер — только после успешной отправки
install -d -m 700 "$(dirname "$STATE")"
echo "$LATEST" > "$STATE"

echo "Готово: $LATEST отправлен на $REPLICA"
```

Три урока Фазы 1, которые повторяются здесь:

- после `ssh` **ничего не передаётся** — `force-command` подменяет команду целиком;
- маркер пишется **после** успешной отправки, иначе следующий запуск повторит
  неудачный инкремент;
- `set -o pipefail` обязателен: без него ошибка в `zfs send` тонет в конвейере.

### Шаг 5. Первый прогон и проверка

```sh
# на fbsd-3-sel
sudo /usr/local/sbin/jails-replication.sh

# на fbsd-2-sel
zfs list -t snapshot -r zroot/tank/repl-jails | head
zfs list -o name,mountpoint zroot/tank/repl-jails
```

Ожидание: на реплике появились датасеты jail'ов со снапшотом `jails-<штамп>`,
ничего не смонтировано (`-u`).

### Шаг 6. Расписание и ротация

```sh
# на fbsd-3-sel
sudo crontab -e
30 3 * * * /usr/local/sbin/jails-replication.sh >> /var/log/jails-replication.log 2>&1
```

Ротация на master'е — держать последние семь снапшотов, старые удалять:

```sh
zfs list -t snapshot -H -s creation -o name -d 1 -r zroot/tank/jails \
  | grep '@jails-' | head -n -7 | while read -r snap; do zfs destroy "$snap"; done
```

На реплике снапшоты накапливаются: канал `zfs-repl-jails` умеет только
`zfs receive`, чистить их придётся отдельной административной командой.

## Приёмка (тестирование)

- [ ] `zfs list -t snapshot -r zroot/tank/repl-jails` на реплике показывает снапшот после первого прогона
- [ ] Повторный прогон отправляет инкремент, а не полный поток
- [ ] Принудительная ошибка отправки не обновляет маркер `/var/db/zfs-replication/last-snapshot-jails`
- [ ] Вход под `zfs-repl-jails` с чужого адреса отклоняется (`from=`)
- [ ] Любая команда, переданная после адреса узла, подменяется на `zfs receive` и не выполняется
- [ ] На реплике ничего не смонтировано: `zfs list -o mountpoint zroot/tank/repl-jails`
