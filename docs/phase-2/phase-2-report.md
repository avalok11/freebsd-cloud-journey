# Phase 2 — Jail Report

Отчёт по работе с jails, Bastille, bhyve и аналитикой на FreeBSD 15.1 в Фазе 2.
Заполняется по дням Недель 1–4 (Дни 0–12).

> **Что здесь и что не здесь.** Этот файл — **механизмы и детали**: команды, реальный
> вывод терминала, параметры, схемы, технические грабли. Решения уровня фазы (что
> строим, какие ноды трогаем, почему так) и чеклисты живут в
> [`README.md`](./README.md). Чтобы не было двух источников правды, решения не
> дублируются: здесь они лежат рядом с соответствующими командами.

> **Нумерация дней** — по плану фазы ([`README.md`](./README.md)). Дни 0–2 выпали
> из плана: они появились, когда `fbsd-1-sel` выбыла из-за нехватки ресурсов в
> Selectel и на стенд пришлось ставить новую ноду. День 0 — развёртывание ноды,
> День 1 — восстановление данных, День 2 — установка Bastille.

---

## День 0 — Развёртывание `fbsd-3-sel` (2026-10-27)

**Нода:** fbsd-3-sel (Selectel, FreeBSD 15.1 amd64, 4 ГБ RAM, 40 ГБ SSD, приватный IP `172.16.0.5`)

### Почему этот день вообще появился

Миграция компаний в ДЦ Selectel исчерпала свободные ресурсы: `fbsd-1-sel` —
бывший master и единственный jump-host к реплике — **не запускается**. `fbsd-ca-sel`
и `fbsd-2-sel` работают: они на другом физическом сервере, который не затронут.

Что было потеряно: доступ к `fbsd-2-sel` (её единственный путь — через
`fbsd-1-sel`), master-датасет и источник репликации.

### Ключевое решение: дополнение, а не замена

Адреса не переиспользуются. `172.16.0.2` остаётся за выбывшей нодой,
`fbsd-3-sel` получила `172.16.0.5`. Данные не теряются, а дублируются: master
поднимаем заново и восстанавливаем **с собственной реплики** — это готовый
DR-сценарий, проверенный в Фазе 1 на failover.

### Параметры VPS

| Параметр | Значение | Комментарий |
|---|---|---|
| RAM | 4 ГБ | снимает риск bhyve (гость 512 МБ) и даёт запас под CARP/HAProxy Фазы 3 |
| Диск | 40 ГБ | |
| IP | `172.16.0.5` | приватный, внутри сети Selectel |
| vCPU | 2 по плану | фактическое значение отдельно не подтверждалось |

### ZFS-структура: пул пришёл с образом

```
$ zpool status zroot
  pool: zroot
 state: ONLINE
config:

	NAME        STATE     READ WRITE CKSUM
	zroot       ONLINE       0     0     0
	  da0p3     ONLINE       0     0     0

errors: No known data errors
```

Команда `zpool create zroot /dev/da0` из первоначального плана на этой ноде
**не выполнялась** — пул уже пришёл с образом Selectel, и повторный `zpool create`
его бы сломал. На `fbsd-1-sel` пул создавался руками, потому что там был другой
путь установки; здесь — нет.

```
$ zfs list zroot/tank
NAME         USED  AVAIL  REFER  MOUNTPOINT
zroot/tank   688K  35.4G    96K  /zroot/tank
```

### Hardening и сертификаты

Применены PF, sshguard, TOTP, host-сертификат через CA, баннер. Конфиги сохранены
в репозитории **как применены** — [`config/fbsd-3-sel/`](../../config/fbsd-3-sel/),
расхождения с целевым состоянием зафиксированы в README ноды.

### Подводные камни Дня 0

**`nullok` вырождает второй фактор.** В `/etc/pam.d/sshd`:

```
auth sufficient /usr/local/lib/pam_google_authenticator.so nullok
auth required   pam_unix.so no_warn try_first_pass
```

при `AuthenticationMethods publickey,keyboard-interactive:pam` в
`00-hardening.conf`. `nullok` для пользователя **без** TOTP-секрета возвращает
**успех**, ничего не спрашивая; `sufficient` немедленно завершает стек PAM, и
`pam_unix` не выполняется вовсе. Итог: для такого пользователя второй фактор —
формальность, фактически остаётся один. Исправление — убрать `nullok`.

Здесь же была ошибка в моей же документации: «исправление» предлагалось сделать
через `auth required`. В PAM `required` не прерывает стек при успехе — после него
продолжают выполняться остальные `required`-модули. С `required` на обоих
получилось бы требование TOTP **и** пароля одновременно. Правильно — снять
`nullok` и оставить `sufficient`: успешный TOTP немедленно завершает стек, пароль
не спрашивается.

**Баннер CA-ноды на обычной ноде.** `issue.net` был скопирован с `fbsd-ca-sel`
вместе с текстом «This is a SECURITY-SENSITIVE node (SSH CA)». Нода не CA, и по
логин-экрану нельзя понять, где ты находишься. Плюс опечатка в адресе поддержки:
`a.@gmail.com` вместо `a@gmail.com`. Общее правило: **при копировании конфигов
с ноды на ноду проверяй, что идентичность ноды в них изменилась** — баннер,
hostname, ключи CA.

**Раскладка файлов CA различалась между нодами.** `ca.conf` на `fbsd-3-sel`
указывал `TrustedUserCAKeys /etc/ssh/user_ca.pub` и
`RevokedKeys /etc/ssh/revoked_keys`, на `fbsd-2-sel` — `/etc/ssh/ca/...`.
Для обеих директив это **путь**, а не указание «использовать CRL»: файл, положенный
не по указанному пути, sshd просто не прочитает, и **отзыв сертификата не
сработает молча** — при полностью успешном виде процедуры. Выровнено на
`/etc/ssh/ca/` для всего стенда.

**Ошибочное утверждение про host-сертификат.** Я утверждал, что сертификат обязан
лежать рядом с приватным host-ключом. Это **клиентское** правило (для
*пользовательских* ключей клиент `ssh` ищет `<имя_ключа>-cert.pub` рядом с
приватным ключом). Для host-сертификата директива `HostCertificate` принимает
явный путь, а требование одно — публичный ключ в сертификате должен совпадать с
host-ключом из `HostKey`:

> Specifies a file containing a public host certificate. The certificate's public
> key must match a private host key already specified by HostKey.
> — `sshd_config(5)`

**Апгрейд ресурсов ноды (2026-11-28).** VPS расширен: было 2 vCPU / 4 ГБ RAM,
стало **4 vCPU (2,2–2,4 ГГц) / 8 ГБ RAM**. Это снимает главный риск Фазы 2 по
памяти: раньше на 4 ГБ одновременно жили ZFS-репликация, jail'ы, а в День 10
ещё и bhyve с Debian. Теперь PG + Metabase + bhyve помещаются с запасом
(план — в [`10-analytics-plan.md`](./10-analytics-plan.md) → «Ресурсы»).
Параметры ноды обновлены в [`config/fbsd-3-sel/README.md`](../../config/fbsd-3-sel/README.md).

**PF на ноде упрощённый относительно единого ruleset.** Нет `antispoof quick for
$ext_if`, переменная SSH-порта называется `tcp_service` вместо `tcp_services`, а
`set skip on lo0` вместо `set skip on lo` — последнее важно для Bastille. Сведение
с `docs/phase-1/pf-ruleset.conf` отложено на День 3.

## День 1 — Восстановление данных и смена ключа (2026-10-30)

**Цель:** вернуть стенду рабочее состояние — доступ к реплике, данные master'а и
рабочий цикл репликации.

### Шаг 1. `fbsd-3-sel` становится jump-host'ом

Прямого маршрута с Mac M4 к `fbsd-2-sel` нет — у реплики только приватный IP и
единственный путь был через выбывшую `fbsd-1-sel`. Новая нода с публичным IP
стала этим путём. В `~/.ssh/config` на Mac:

```
Host fbsd-2-sel
    HostName 172.16.0.4
    User avalok11
    IdentityFile ~/.ssh/freebsd_lab
    IdentitiesOnly yes
    ProxyJump fbsd-3-sel
```

```
$ ssh fbsd-2-sel 'hostname; zfs list -t snapshot -o name -r zroot/tank/repl'
fbsd-2-sel.lab.sel
NAME
zroot/tank/repl@repl-1
zroot/tank/repl@repl-2
zroot/tank/repl@repl-3
zroot/tank/repl@repl-4
zroot/tank/repl@repl-5
```

Чтобы jump-host работал, на `fbsd-3-sel` пришлось разрешить TCP-forwarding с
ограничением по адресам — иначе `ssh -J` давал
`channel 0: open failed: administratively prohibited`:

```
DisableForwarding no
AllowTcpForwarding yes
PermitOpen 172.16.0.4:22
PermitOpen 172.16.0.3:22
```

`PermitOpen` ограничивает и SOCKS-прокси (`-D`), то есть «открыть» здесь
означает ровно два адреса — реплику и CA.

### Шаг 2. Восстановление данных с реплики

Это и есть DR-сценарий: master поднимается с собственной реплики. Поток —
`zfs send -R` со всеми снапшотами, приём — `zfs receive` в новый датасет.

Предусловие: `zroot/tank` на новом master'е должен существовать, иначе `zfs receive`
не сможет создать в нём `zroot/tank/data`.

```sh
ssh fbsd-3-sel 'zfs list zroot/tank' || \
  ssh fbsd-3-sel 'sudo zfs create zroot/tank && sudo zfs set compression=lz4 atime=off zroot/tank'

ssh fbsd-2-sel 'sudo zfs send -R zroot/tank/repl@repl-5' \
  | ssh fbsd-3-sel 'sudo -n zfs receive zroot/tank/data'
```

`sudo` на реплике требует пароля, поэтому в конвейере пароль ввести нельзя —
поток перекачивался через файл:

```sh
ssh fbsd-2-sel 'sudo zfs send -R zroot/tank/repl@repl-5 > /tmp/restore.zfs'
scp fbsd-2-sel:/tmp/restore.zfs /tmp/
scp /tmp/restore.zfs fbsd-3-sel:/tmp/
ssh fbsd-3-sel 'sudo zfs receive zroot/tank/data < /tmp/restore.zfs'
```

Результат на новом master'е:

```
$ zfs list -t snapshot -o name -r zroot/tank/data
NAME
zroot/tank/data@repl-1
zroot/tank/data@repl-2
zroot/tank/data@repl-3
zroot/tank/data@repl-4
zroot/tank/data@repl-5
```

Файлы на месте, но лежат не в корне датасета, а в двух подкаталогах — так было
на `fbsd-1-sel`, и `zfs send -R` переносит структуру как есть:

```
$ find /zroot/tank/data/test -type f | wc -l        # 100
$ find /zroot/tank/data/repl-test -type f | wc -l   # 14
```

### Шаг 3. Ключ репликации: ротация не потребовалась

План предполагал, что приватный ключ `zfs_repl` потерян вместе с нодой, и
предписывал выпустить новый, подписать его на CA **в отдельном каталоге**
(`zfs_repl_3`) и отозвать старый через CRL — первый реальный отзыв сертификата в
курсе.

Фактически ключ **уцелел**: он был в бэкапе (KeePassXC), поэтому на новый master'е
просто переиспользован — тот же приватный ключ, тот же сертификат, тот же
principal `zfs-repl`. Отзывать нечего, CRL не пересобирался, каталог
`zfs_repl_3` на CA не создавался.

Побочный эффект: **первая задуманная ротация ключа и первый отзыв сертификата в
курсе не состоялись.** Процедура осталась в плане как регламент на случай реальной
утечки.

Ловушку в CA мы нашли и закрыли заранее, при разборе скрипта: `sign-user-cert.sh`
копирует публичный ключ в каталог CA только если там ещё нет файла с таким
именем, а `ssh-keygen -s` подписывает **файл из каталога**, а не переданный.
Повторная подпись в тот же каталог выпустила бы сертификат **на старый ключ** —
новый приватный ему не соответствует, и вход на реплику упал бы с невнятной
ошибкой, при которой виноватой выглядела бы реплика, а не CA. Скрипт теперь
сверяет ключи и отказывается с объяснением.

### Шаг 4. `from=` на реплике

```
$ cat /etc/ssh/auth_principals/zfs-repl
from="172.16.0.2,172.16.0.5",command="/usr/bin/env /sbin/zfs receive -F zroot/tank/repl",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty zfs-repl
```

### Шаг 5. Маркер и скрипт репликации

Скрипт `zfs-replication.sh` жил только на `fbsd-1-sel`; на новой ноде его не
было, а шаг проверки цикла его вызывает. Установлен в
`/usr/local/sbin/zfs-replication.sh` с константами:

```
DATASET="zroot/tank/data"
REPLICA="zfs-repl@172.16.0.4"
KEY="/root/.ssh/zfs_repl"
STATE="/var/db/zfs-replication/last-snapshot"
```

`DATASET` и `REPLICA` менять не пришлось: нода стала master'ом с тем же набором
датасетов, реплика осталась прежней.

### Шаг 6. Сквозной цикл

```sh
ssh fbsd-3-sel 'sudo zfs snapshot zroot/tank/data@repl-6 && sudo /usr/local/sbin/zfs-replication.sh'
```

```
$ ssh fbsd-2-sel 'zfs list -t snapshot -o name -r zroot/tank/repl'
NAME
zroot/tank/repl@repl-1
zroot/tank/repl@repl-2
zroot/tank/repl@repl-3
zroot/tank/repl@repl-4
zroot/tank/repl@repl-5
zroot/tank/repl@repl-6
```

Стенд снова живой: `fbsd-3-sel` — источник данных, `fbsd-2-sel` — реплика,
доступ к реплике идёт через новый jump-host.

### Подводные камни Дня 1

**Опечатка в `from=` закрывает доступ молча.** Сначала получилось
`from="172.16.0.2,172.6.0.5"` — потерянная цифра `1` в адресе нового master'а.
sshd сравнивает адрес источника посимвольно и просто отказывает в
аутентификации; скрипт репликации падает на `Permission denied (publickey)`, а
снапшот `@repl-6` при этом **создаётся** — и снапшот на master'е выглядит как
успех. Проверять надо **реплику**, а не master.

**Маркер надёжнее списка снапшотов.** `/var/db/zfs-replication/last-snapshot`
пишется **только после** успешной отправки: при ошибке `set -e` прерывает
скрипт, маркер остаётся прежним. Поэтому `repl-6` в маркере доказывает
доставку, а `@repl-6` в `zfs list` на master'е — нет.

**`ls -l` показал два каталога, а не файлы.** Данные лежат в подкаталогах
`test/` и `repl-test/`; считать надо рекурсивно через `find`.

**Сертификат обязан лежать рядом с приватным ключом.** На master'е это
`/root/.ssh/zfs_repl-cert.pub` рядом с `/root/.ssh/zfs_repl` — иначе клиент
предъявит голый публичный ключ, а у `zfs-repl` намеренно нет
`authorized_keys`, и вход откажет. Это клиентское правило, в отличие от
host-сертификата (см. День 0).

**`ssh-keygen` без `-N ""` спрашивает passphrase и зависает.** У сервисного
ключа пароля быть не должно: скрипт репликации работает без участия человека
(в Фазе 4 — из cron).

**Два master'а на одну реплику.** В `from=` оставлены оба адреса, а сервисный
ключ теперь лежит на новом master'е. Пока `fbsd-1-sel` не запускается — безопасно.
Но если она вернётся и запустит свою репликацию, на реплике окажется **два
источника с одним ключом**: инкременты перестанут быть линейной цепочкой, и
`zfs receive` начнёт отвергать потоки. Убрать `172.16.0.2` из списка, когда роль
`fbsd-1-sel` определится.

## День 2 — Bastille: установка и bootstrap (2026-11-05)

**Нода:** fbsd-3-sel (стала master'ом: ZFS, репликация, jails, Bastille, bhyve)

### Установка

```sh
sudo pkg install -y bastille
```

Актуальная на момент установки версия — **1.4.4**.

### `bastille.conf`

Файл создаётся автоматически: при первом запуске любой команды `bastille`
срабатывает `bastille_conf_check`, который копирует
`bastille.conf.sample` в `bastille.conf`. Дальше — три параметра:

```sh
sudo sysrc -f /usr/local/etc/bastille/bastille.conf \
  bastille_zfs_enable=YES \
  bastille_zfs_zpool=zroot \
  bastille_zfs_prefix=tank/jails
```

`bastille_zfs_enable` по умолчанию **`NO`** — без него jail'ы создавались бы
просто каталогами на UFS, и вся история со снапшотами ZFS не работала бы.

`bastille_zfs_prefix` — датасет **без имени пула**, пул задаётся отдельно. Плюс
Bastille добавляет к префиксу `/jails/<имя>` сам, поэтому при `tank/jails` jail'ы
лежат в `zroot/tank/jails/jails/<имя>`. Двойное «jails» — осознанный размен:
Bastille получает отдельный датасет вместо `zroot/tank`, где живёт наша
реплицируемая дата. Альтернатива `bastille_zfs_prefix="tank"` дала бы jail'ы
прямо в `zroot/tank/jails/`, но заставила бы Bastille работать с датасетом,
который несёт наши данные.

### `setup`: только два пункта

```sh
sudo bastille setup storage
sudo bastille setup loopback
```

**Кто что создаёт** (проверено по исходникам Bastille 1.4.4):

| Команда | Что делает |
|---|---|
| `bastille setup storage` | **только** пишет в `bastille.conf` `bastille_zfs_enable=YES` и `bastille_zfs_zpool`. Датасеты **не создаёт** |
| `bastille setup loopback` | клонирует `lo1`, переименовывает в `bastille0`, пишет в `rc.conf` `cloned_interfaces+=lo1` и `ifconfig_lo1_name="bastille0"` |
| `bastille bootstrap` | **создаёт всё дерево датасетов**: `${zpool}/${prefix}` (монтируется в `/usr/local/bastille`), `.../jails`, `.../releases`, `.../logs`, `.../templates`, `.../backups`, `.../cache` |
| `bastille create` | создаёт датасет конкретного jail'а: `${zpool}/${prefix}/jails/<имя>` и `.../root` |

Отсюда порядок: `bastille_zfs_enable` и `bastille_zfs_zpool` должны быть
выставлены **до** `bootstrap` — иначе дерево создастся по умолчанию
(`zroot/bastille/...`), а не там, где мы решили.

### Bootstrap через pkgbase

В FreeBSD 15 базовая система управляется через `pkgbase`, поэтому тонкие jail'ы
собираются так:

```sh
sudo bastille bootstrap --pkgbase 15.1-RELEASE
```

Bastille использует **собственный** repo-конфиг для pkgbase, так что ветка
(`latest`/`quarterly`) в системном `pkg` не важна; установка неинтерактивная
(`ASSUME_ALWAYS_YES`). Имя пакета в конфиге — `base-jail`, а префикс
`FreeBSD-set-` Bastille подставляет сама: реально ставится `FreeBSD-set-base-jail`.

### Дерево датасетов

```
$ sudo zfs list -r zroot/tank/jails
NAME                                     USED  AVAIL  REFER  MOUNTPOINT
zroot/tank/jails                         515M  34.9G   104K  /usr/local/bastille
zroot/tank/jails/backups                  96K  34.9G    96K  /usr/local/bastille/backups
zroot/tank/jails/cache                   192K  34.9G    96K  /usr/local/bastille/cache
zroot/tank/jails/cache/15.1-RELEASE       96K  34.9G    96K  /usr/local/bastille/cache/15.1-RELEASE
zroot/tank/jails/jails                    96K  34.9G    96K  /usr/local/bastille/jails
zroot/tank/jails/logs                     96K  34.9G    96K  /var/log/bastille
zroot/tank/jails/releases                514M  34.9G    96K  /usr/local/bastille/releases
zroot/tank/jails/releases/15.1-RELEASE   514M  34.9G   514M  /usr/local/bastille/releases/15.1-RELEASE
zroot/tank/jails/templates                96K  34.9G    96K  /usr/local/bastille/templates
```

Релиз — 514 МБ, это и есть установленный `FreeBSD-set-base-jail`.

```
$ sudo bastille list
 JID  Name        Boot  Prio  State  Type   IP Address  Published Ports  Release  Tags
```

Пусто — **так и должно быть**: `bastille list` показывает jail'ы, а их создание
(`bastille create`) запланировано на День 3. Релиз проверяется отдельно:

```sh
sudo bastille list releases
```

```
15.1-RELEASE-p6
```

> **Уточнение (2026-11-06):** `15.1-RELEASE-p6` — это **не другое имя релиза**, а
> patch-level userland'а внутри `15.1-RELEASE`. В Bastille 1.4.4 диспетчер
> вызывает `list_release "-p"` безусловно (`list.sh`), и флаг `-p` печатает
> `USERLAND_VERSION` из `bin/freebsd-version`. Имя каталога релиза — то, что
> показывает `zfs list` для `zroot/tank/jails/releases`, то есть
> `15.1-RELEASE`. Именно его и надо указывать в `bastille create`: проверка идёт
> по существованию каталога (`create.sh`: `[ ! -d "${bastille_releasesdir}/${RELEASE}" ]`).

### Подводные камни Дня 2

**`bastille setup firewall` переписывает наш `pf.conf` — и это ломает доступ к
ноде.** Проверено по исходникам 1.4.4 (`setup.sh`, функция `configure_pf`): если
`/etc/pf.conf` существует и не создан Bastille, Bastille **вставляет свой блок
в начало файла**:

```
## Bastille firewall configuration - start
ext_if="vtnet0"

set block-policy return
scrub in on $ext_if all fragment reassemble
set skip on lo

table <jails> persist
nat on $ext_if from <jails> to any -> ($ext_if:0)
rdr-anchor "rdr/*"

block in all
pass out quick keep state
antispoof for $ext_if

anchor "bastille/*"
pass in proto tcp from any to any port ssh flags S/SA keep state
## Bastille firewall configuration - end
```

В PF выигрывает **последнее совпавшее** правило («For `block` and `pass`, the last
matching rule decides what action is taken», `pf.conf(5)`, раздел PACKET FILTERING;
OpenBSD PF FAQ: «The last matching rule wins»), поэтому блок Bastille сам по себе
не «обрубает» SSH — наши разрешения, стоящие ниже, его перебьют. Реальный вред
в другом: дублируются `scrub`, NAT и anchor'ы, `set block-policy return` меняет
политику блокировки для всего ruleset, а `pass out quick keep state` из блока
Bastille оказывается выше нашего ruleset'а и становится терминальным для
исходящего трафика. Плюс файл в репозитории перестаёт соответствовать ноде.
Голый `bastille setup` (без опций) вызывает `configure_pf` наравне с остальными
шагами, поэтому он опасен так же.

Поэтому запускались только `setup storage` и `setup loopback`, а anchor'ы Bastille
добавляются в наш `pf-ruleset.conf` вручную — на Дне 3. Блок Bastille заодно
показывает, что он ожидает увидеть: `table <jails>`, `nat from <jails>`,
`rdr-anchor "rdr/*"`, `anchor "bastille/*"` и `set skip on lo` — то есть ровно то,
что мы и собирались дописать.

**`setup storage` не создаёт датасеты.** Он только пишет два параметра в конфиг.
Дерево создаёт `bootstrap`. Кто-то, ожидая датасет сразу после `setup storage`,
не дождётся его — и решит, что ZFS-режим не включился.

**`setup loopback` изменил `/etc/rc.conf` на ноде** — добавил
`cloned_interfaces+=lo1` и `ifconfig_lo1_name="bastille0"`. Значит, копия
`config/fbsd-3-sel/etc/rc.conf` в репозитории устарела: инвариант папки `config/`
— «как применено», и её надо обновить под фактическое состояние.

**Клонированный `bastille0` принадлежит группе `lo`, а не `lo0`.** Значит,
`set skip on lo0` из текущего ruleset не покрывает трафик jail'ов, и в День 3
нужно менять на `set skip on lo`. В собственном блоке Bastille `set skip on lo`
уже есть — то есть наша правка совпадает с тем, что Bastille считает правильным.

## День 3 — Первый jail с VNET

### Шаг 0 — фактическое состояние ноды (2026-11-06)

Прежде чем что-то менять — сняли состояние. Оказалось, PF на ноде **работает**,
а порядок правил **правильный**, и подтвердили это счётчики, а не рассуждения.

`pfctl -si`:

```
Status: Enabled for 0 days 00:16:39           Debug: Urgent

State Table                          Total             Rate
  current entries                        4
  searches                           13756           13.8/s
  inserts                              159            0.2/s
  removals                             155            0.2/s
Counters
  match                                525            0.5/s
```

`pfctl -sr -v` — загруженные правила и их счётчики:

| Правило | Evaluations | Packets | States |
|---|---|---|---|
| `scrub in on vtnet0 all fragment reassemble` | 27059 | 17907 | 0 |
| `block drop in quick on vtnet0 from <sshguard> to any` | 525 | 0 | 0 |
| `block drop in all` | 374 | **366** | 0 |
| `pass out all flags S/SA keep state` | 525 | 462 | 3 |
| `pass in inet proto tcp from any to any port = ssh flags S/SA keep state` | 525 | **12935** | 1 |
| `pass inet proto icmp all keep state` | 525 | 4 | 0 |

**Как это читать — и почему порядок правил решает всё.** В PF для
**фильтрующих** правил (`pass`/`block`) выигрывает **последнее совпавшее**
(`pf.conf(5)`, раздел PACKET FILTERING: «For `block` and `pass`, the last
matching rule decides what action is taken»). Фраза «первое совпадение решает»
тоже есть в man-странице, но относится к секции **трансляции** (`nat`/`rdr`).
Поэтому `block in all`, стоящий **выше** разрешений, им не мешает: SSH-правило
совпало позже и выиграло — 12935 пакетов, одна state. 366 пакетов под
`block drop in all` — входящий мусор, которому не соответствует ни SSH, ни
ICMP. Значит, фильтрация действительно в силе, а загруженный ruleset совпадает
с файлом на ноде.

> **Грабли: `pfctl -s rulesets` — это OpenBSD-синтаксис.** FreeBSD-pfctl отвечает
> `Unknown show modifier 'rulesets'` и печатает usage. В FreeBSD есть
> `-s Running` (загруженные ruleset'ы) и `-s Anchors` (anchor'ы); полный список
> модификаторов — в `showopt_list[]` (`sbin/pfctl/pfctl.c`).

**Чего на ноде в PF не хватает** (добавит ruleset v3.1): `antispoof quick for
$ext_if`, `set block-policy return`, `table <jails>`, `rdr-anchor "rdr/*"`,
`anchor "bastille/*"`, `set skip` на **группу** `lo` вместо `lo0` (клонированный
`bastille0` принадлежит группе `lo`), и NAT для подсети jail'ов.

**Bastille.** `bastille version` → 1.4.4. `bastille.conf` снят с ноды и
сохранён в репозитории:
[`config/fbsd-3-sel/usr/local/etc/bastille/bastille.conf`](../../config/fbsd-3-sel/usr/local/etc/bastille/bastille.conf).
Значения совпадают с планом (`bastille_zfs_enable=YES`, `bastille_zfs_zpool=zroot`,
`bastille_zfs_prefix="tank/jails"`, `bastille_network_vnet_type="if_bridge"`,
`bastille_network_pf_ext_if="ext_if"`, `bastille_network_pf_table="jails"`), но
`bastille_network_gateway=""` — пусто. Без него Bastille взял бы шлюз маршрута
по умолчанию хоста (`172.16.0.1`), а это не наш шлюз `10.10.10.1` на мосте.

**`rc.conf`.** `cloned_interfaces="lo1"` и `ifconfig_lo1_name="bastille0"` (от
`setup loopback`), `pf_enable="YES"`. Переменной `bastille_enable` нет — её
ставит только полный `bastille setup`, который мы не запускали, значит jail'ы
не поднимутся при загрузке ноды.

**Мелочи.** `bastille list` (как и почти все команды Bastille) требует root:
без `sudo` отвечает `Bastille: Permission Denied / root / sudo / doas required`.

### Шаги 1–2 — VNET, мост и форвардинг (2026-11-06)

```sh
# Шаг 1 — подготовка VNET
sudo bastille setup vnet
sudo sysrc bastille_network_gateway=10.10.10.1

# Шаг 2 — мост, шлюз jail'ов, форвардинг
sudo sysrc cloned_interfaces+=bridge0
sudo sysrc ifconfig_bridge0="inet 10.10.10.1/24 up"
sudo sysrc gateway_enable=YES
sudo sysrc bastille_enable=YES

sudo ifconfig bridge0 create
sudo ifconfig bridge0 inet 10.10.10.1/24 up
sudo sysctl net.inet.ip.forwarding=1
```

Вывод:

```
$ ifconfig bridge0
bridge0: flags=1008843<UP,BROADCAST,RUNNING,SIMPLEX,MULTICAST,LOWER_UP> metric 0 mtu 1500
	options=10<VLAN_HWTAGGING>
	ether 58:9c:fc:10:36:a7
	inet 10.10.10.1 netmask 0xffffff00 broadcast 10.10.10.255
	id 00:00:00:00:00:00 priority 32768 hellotime 2 fwddelay 15
	maxage 20 holdcnt 6 proto rstp maxaddr 2000 timeout 1200
	root id 00:00:00:00:00:00 priority 32768 ifcost 0 port 0
	bridge flags=0<>
	groups: bridge
	nd6 options=9<PERFORMNUD,IFDISABLED>

$ sysctl net.inet.ip.forwarding
net.inet.ip.forwarding: 1

$ netstat -rn | head
Routing tables

Internet:
Destination        Gateway            Flags         Netif Expire
default            172.16.0.1         UGS          vtnet0
10.10.10.0/24      link#4             U           bridge0
10.10.10.1         link#2             UHS             lo0
127.0.0.1          link#2             UH              lo0
172.16.0.0/16      link#1             U            vtnet0
172.16.0.5         link#2             UHS             lo0
```

**Что подтверждено выводом, а что — только фактом выполнения команды:**

| Что | Статус |
|---|---|
| `bridge0` создан, поднят, с адресом `10.10.10.1/24` | **подтверждено выводом** |
| `groups: bridge` — интерфейс в группе мостов | **подтверждено выводом**; именно это проверяет `bastille create -B` (`ifconfig -g bridge \| grep -owq`) |
| `net.inet.ip.forwarding: 1` — форвардинг включён | **подтверждено выводом** |
| маршрут `10.10.10.0/24 → bridge0` | **подтверждено выводом** — подсеть jail'ов напрямую подключена к мосту, шлюз jail'ов `10.10.10.1` |
| `bastille setup vnet` (`jib` + `/etc/devfs.rules`) | **подтверждено 2026-11-28** — см. вывод ниже |
| `bastille_network_gateway=10.10.10.1` в `bastille.conf` | **применено 2026-11-28** правкой через `sed`; мёртвой переменной в `/etc/rc.conf` нет — см. вывод ниже |
| `bastille_enable=YES` в `rc.conf` | команда выполнена, но **вывод `grep` не попал в переписку** — без этой переменной jail'ы не поднимутся при загрузке; см. ниже |

Список members у моста пуст — **так и должно быть**: хост-сторона `epair`
(`e0a_web`) добавляется в мост при создании jail'а (`exec.prestart` в
`jail.conf`), а не заранее.

Строка `10.10.10.1 link#2 UHS lo0` в таблице маршрутизации — обычное дело:
это маршрут доставки локальному адресу самого хоста, такие всегда указывают на
`lo0`. Интересует соседняя строка — `10.10.10.0/24 link#4 U bridge0`: именно
она означает, что подсеть jail'ов подключена к мосту.

### Подтверждение Шагов 1–2 (2026-11-28)

Через три недели после выполнения шагов хвосты закрыты проверкой на ноде:

```
$ ls -l /usr/local/bin/jib
-r-xr--r--  1 root wheel 11845 Nov  6 19:03 /usr/local/bin/jib

$ cat /etc/devfs.rules
[bastille_vnet=13]
add include $devfsrules_hide_all
add include $devfsrules_unhide_basic
add include $devfsrules_unhide_login
add include $devfsrules_jail
add include $devfsrules_jail_vnet
add path 'bpf*' unhide

$ grep bastille_network_gateway /usr/local/etc/bastille/bastille.conf
bastille_network_gateway="10.10.10.1"
bastille_network_gateway6=""                                          ## default: ""

$ grep -n bastille_network_gateway /etc/rc.conf
(пусто)
```

Итак:

- `bastille setup vnet` **отработал** — `jib` на месте (дата 6 ноября, время 19:03),
  ruleset `bastille_vnet=13` в `/etc/devfs.rules` создан. Значит, jail'ы получат
  `/dev/bpf` и полный набор устройств — шаг можно считать закрытым;
- шлюз jail'ов **применён** в `bastille.conf` (значение `10.10.10.1` на месте);
- в `/etc/rc.conf` мёртвой переменной `bastille_network_gateway` **нет** — то есть
  тот самый `sysrc` ничего лишнего не оставил.

**Что осталось неподтверждённым.** Последняя команда проверки
(`grep -nE 'cloned_interfaces|ifconfig_bridge0|gateway_enable|bastille_enable' /etc/rc.conf`)
не попала в переписку — вывода нет. Поэтому наличие в `/etc/rc.conf` строк
`cloned_interfaces="lo1 bridge0"`, `ifconfig_bridge0=...`, `gateway_enable="YES"`
и `bastille_enable="YES"` **не подтверждено**: мост и форвардинг на момент
snapshot'а 2026-11-06 точно были подняты вручную (`ifconfig bridge0 create`,
`ifconfig bridge0 inet 10.10.10.1/24 up`, `sysctl net.inet.ip.forwarding=1`),
но сохранятся ли они после перезагрузки — вопрос открытый. Проверяется на Шаге 3,
файл `rc.conf` переснимается с ноды целиком.

**Грабли: `sysrc` и `bastille.conf` — разные файлы.** Шлюз jail'ов задавался
командой `sudo sysrc bastille_network_gateway=10.10.10.1`, и она **ничего не
сделала**: `sysrc` по умолчанию пишет в **`/etc/rc.conf`**, а Bastille читает
**только** свой конфиг — `common.sh` (1.4.4) делает `. ${BASTILLE_CONFIG}`, где
`BASTILLE_CONFIG=/usr/local/etc/bastille/bastille.conf`. Про `/etc/rc.conf`
Bastille не знает, поэтому переменная, записанная туда, лежит мёртвым грузом.

Проверено на ноде: `grep bastille_network_gateway /usr/local/etc/bastille/bastille.conf`
по-прежнему даёт `bastille_network_gateway=""`.

Разделить эти два мира легко по названию переменной:

| Переменная | Где живёт | Чем править |
|---|---|---|
| `bastille_enable` | `/etc/rc.conf` — её читает `/usr/local/etc/rc.d/bastille` | `sysrc` ✓ |
| `cloned_interfaces`, `ifconfig_bridge0`, `gateway_enable` | `/etc/rc.conf` | `sysrc` ✓ |
| `bastille_network_gateway`, `bastille_zfs_*` | `/usr/local/etc/bastille/bastille.conf` | `sed` по файлу ✗ `sysrc` |

`bastille.conf` — не rc.conf, а shell-формат `KEY="value"` с комментариями
`## default: ...`; Bastille сам правит его через `sed` (`common.sh` добавляет
`bastille_network_vnet_type` именно так). Поэтому правим так же — `sed`,
сохраняя комментарий и выравнивание:

```sh
sudo sed -i '' 's|^bastille_network_gateway="".*|bastille_network_gateway="10.10.10.1"                                 ## default: ""|' \
     /usr/local/etc/bastille/bastille.conf
```

Заодно стоит проверить, не осталась ли мёртвая переменная в `/etc/rc.conf`:
`grep -n bastille_network_gateway /etc/rc.conf` — если есть, удалить
(`sudo sysrc -x bastille_network_gateway`).

### Шаг 3 — применение ruleset v3.1 (2026-11-28)

Ruleset применён с автооткатом по таймеру: сначала `pfctl -nf` (проверка
синтаксиса), затем `pfctl -f`, новая SSH-сессия для проверки, и только потом
отмена автоотката. Загруженные правила:

```
$ sudo pfctl -sr
scrub in on vtnet0 all fragment reassemble
block drop in quick on ! vtnet0 inet from 172.16.0.0/16 to any
block drop in quick inet from 172.16.0.5 to any
block drop in quick on vtnet0 from <sshguard> to any
block return in all
pass in on bridge0 inet from 10.10.10.0/24 to 10.10.10.1 flags S/SA keep state
pass in on bridge0 inet from 10.10.10.0/24 to ! 10.10.10.0/24 flags S/SA keep state
pass in inet proto tcp from any to any port = ssh flags S/SA keep state
pass in on vtnet0 inet proto tcp from any to 10.10.10.10 port = http flags S/SA keep state
pass proto icmp all keep state
pass out all flags S/SA keep state
anchor "bastille/*" all
```

Что видно:

- `block return in all` — работает `set block-policy return`, catch-all на месте;
- **правила-разрешения стоят НИЖЕ catch-all** — ровно как задумано: в PF
  выигрывает последнее совпавшее, поэтому SSH-разрешение перебивает `block in all`;
- `port = http` в правиле проброса — `rdr` на 80/tcp в jail;
- `set skip on lo` отработал, jail'ы не видят filter-правил хоста.

> **Грабли: порядок загруженных правил не обязан совпадать с порядком в файле.**
> В файле `pf-ruleset-jails.conf` sshguard-правило идёт **первым**, а
> `antispoof` — вторым; в загруженном ruleset'е наоборот: сначала два
> раскрытых правила `antispoof`, потом sshguard. Причина — **оптимизатор
> ruleset'а**, который включён по умолчанию (`pfctl(8)`: `basic` — «This is the
> default behaviour»). В старом `/etc/pf.conf` ноды стояло
> `set ruleset-optimization none` — поэтому там порядок вывода совпадал с
> файлом один в один; в v3.1 этой строки нет, и оптимизатор перегруппировал
> правила.
>
> На результат это не влияет: оба правила терминальные (`quick`) и оба
> блокируют. Но проверять «правила по строкам» бессмысленно — проверять надо
> смысл: блокировки терминальные, catch-all выше разрешений, разрешения ниже
> catch-all.

### Шаг 4 — создание jail'а

```
$ sudo bastille list
 JID  Name Boot  Prio  State  Type   IP Address   Published Ports  Release          Tags
 2    web  on    99    Up     thin   10.10.10.10  -                15.1-RELEASE-p6  -

$ ifconfig e0a_web
e0a_web: flags=1008943<UP,BROADCAST,RUNNING,PROMISC,SIMPLEX,MULTICAST,LOWER_UP> metric 0 mtu 1500
	description: vnet0 host interface for Bastille jail web
	ether 58:9c:fc:10:f8:61
	groups: epair
	status: active

$ sudo bastille cmd web ifconfig
[web]:
lo0: flags=1008049<UP,LOOPBACK,RUNNING,MULTICAST,LOWER_UP> metric 0 mtu 16384
	inet 127.0.0.1 netmask 0xff000000
	inet6 ::1 prefixlen 128
	groups: lo
vnet0: flags=1008843<UP,BROADCAST,RUNNING,SIMPLEX,MULTICAST,LOWER_UP> metric 0 mtu 1500
	description: jail interface for bridge0
	ether 58:9c:fc:10:59:6f
	inet 10.10.10.10 netmask 0xffffff00 broadcast 10.10.10.255
	groups: epair
	status: active
```

> **Требует проверки: шлюз jail'а, вероятно, неверный.** Jail `web` создавался
> 2026-11-06 командой, в которой `--gateway` стоял **после** позиционных
> аргументов:
>
> ```sh
> sudo bastille create -B web 15.1-RELEASE 10.10.10.10/24 bridge0 --gateway 10.10.10.1
> ```
>
> Разбор опций в `create.sh` 1.4.4 заканчивается на первом позиционном
> аргументе (`*) break`), поэтому `--gateway` был **молча потерян**. Дальше
> шлюз выбирается по цепочке (`create.sh`):
>
> ```sh
> if   [ -n "${OPT_GATEWAY}" ];              then gateway="${OPT_GATEWAY}"
> elif [ -n "${bastille_network_gateway}" ]; then gateway="${bastille_network_gateway}"
> else                                           gateway="$(netstat -4rn | awk '/default/ {print $2}')"
> fi
> ```
>
> 6 ноября `bastille_network_gateway` был ещё пуст, поэтому сработала третья
> ветка — **шлюз маршрута по умолчанию хоста, `172.16.0.1`**, а не `10.10.10.1`.
> Это же объясняет, почему `traceroute` из jail'а упирается в `10.10.10.1`:
> пакеты к `8.8.8.8` идут не на наш шлюз, а на шлюз Selectel, и там теряются —
> трафик jail'а уходит с `src=10.10.10.10`, который Selectel не маршрутизирует.
>
> Для `web2` (создан 2026-11-28) такой проблемы нет: `--gateway` тоже потерялся,
> но `bastille_network_gateway` к тому моменту уже был `10.10.10.1`.
>
> **Проверка и исправление — на ноде:**
>
> ```sh
> sudo bastille cmd web cat /etc/rc.conf | grep -E 'defaultrouter|ifconfig_vnet0'
> sudo bastille cmd web netstat -rn
> ```
>
> Если `defaultrouter` — `172.16.0.1`, то правка:
>
> ```sh
> sudo bastille cmd web sysrc defaultrouter=10.10.10.1
> sudo bastille restart web
> ```

Что подтверждено:

- **изоляция сетевого стека** — внутри jail'а только `lo0` и `vnet0`, своего
  сетевого стека; хостовых интерфейсов не видно;
- **VNET-jail'а получила адрес из сети jail'ов** — `10.10.10.10/24` на `vnet0`;
- хост-сторона пары — `e0a_web`, `groups: epair`, `status: active`;
- jail **thin** и поднят (`Boot: on`, `State: Up`), `bastille_enable=YES`
  отработал.

> **Колонка `Release` — это не имя каталога.** В выводе `15.1-RELEASE-p6`, но
> Bastille берёт её из `USERLAND_VERSION` (исходники 1.4.4, `list.sh`: и в
> `list_release`, и в колонке Release списка jail'ов — `grep -hE
> "^USERLAND_VERSION=" .../bin/freebsd-version`). Имя каталога релиза —
> `15.1-RELEASE`, его и надо указывать в `bastille create`. Так и было сделано,
> jail создался.

### Шаг 5 — nginx внутри jail'а

```
$ sudo bastille cmd web service nginx status
[web]:
nginx is running as pid 8925.

$ sudo bastille cmd web sockstat -4 -l | grep 80
[web]:
www  nginx      8926  6 tcp4  *:80                  *:*                  
root nginx      8925  6 tcp4  *:80                  *:*      
```

### Шаг 6 — проверки

**Хост пингует jail'а:**

```
$ ping -c2 10.10.10.10
64 bytes from 10.10.10.10: icmp_seq=0 ttl=64 time=0.286 ms
```

**Jail пингует шлюз:**

```
$ sudo bastille cmd web ping -c2 10.10.10.1
64 bytes from 10.10.10.1: icmp_seq=0 ttl=64 time=0.217 ms
```

**NAT и rdr — по состояниям PF:**

```
$ sudo pfctl -sn | grep -A1 '^nat'
nat on vtnet0 inet from 10.10.10.0/24 to any -> (vtnet0:0)
rdr on vtnet0 inet proto tcp from any to any port = http -> 10.10.10.10 port 80

$ sudo pfctl -t jails -T show
(пусто)
```

```
$ sudo pfctl -ss | head
all tcp 172.16.0.5:22 <- 94.125.14.43:60342       ESTABLISHED:ESTABLISHED
all tcp 10.10.10.10:80 (172.16.0.5:80) <- 94.125.14.43:64682       FIN_WAIT_2:ESTABLISHED
all tcp 94.125.14.43:64682 -> 10.10.10.10:80       ESTABLISHED:FIN_WAIT_2
```

Читаем состояния:

- `10.10.10.10:80 (172.16.0.5:80) <- 94.125.14.43:64682` — соединение снаружи
  пришло на публичный адрес, **`rdr` перенаправил его на jail**, и в скобках —
  адрес после трансляции (`172.16.0.5:80`);
- `94.125.14.43:64682 -> 10.10.10.10:80` — обратное направление: ответ jail'а
  ушёл наружу от своего адреса и был наNAT'нут на публичный.

**Проброс 80/tcp снаружи работает: страница nginx открывается с Mac.** Это
главная проверка Дня 3 — она прошла.

**Таблица `<jails>` пуста** — так и должно быть: Bastille наполняет её только
для jail'ов **без** VNET, а наш jail — VNET. NAT сделан по подсети, поэтому
пустая таблица ничего не ломает.

> **Одна проверка оказалась неинформативной.** `ping -c2 8.8.8.8` изнутри jail'а
> пинговал **10.10.10.1** (шлюз), а не 8.8.8.8:
>
> ```
> $ sudo bastille cmd web ping -c2 8.8.8.8
> [web]:
> PING 10.10.10.1 (10.10.10.1): 56 data bytes
> ```
>
> То есть имя `8.8.8.8` разрешилось в адрес шлюза. Почему — требует
> `/etc/hosts` и `/etc/resolv.conf` из jail'а: почти наверняка в hosts есть
> запись, отображающая `8.8.8.8` в `10.10.10.1` (резолвер FreeBSD сначала
> смотрит в hosts, и только потом в DNS). **По этому тесту судить о выходе в
> интернет нельзя** — надо проверить правильным адресом, который ни в hosts, ни
> в DNS не переопределяется. Что касается выхода наружу, он подтверждён
> состояниями PF (проброс отработал) и открывающейся страницей nginx.

**Что осталось неподтверждённым:** строки `cloned_interfaces="lo1 bridge0"`,
`ifconfig_bridge0=...`, `gateway_enable="YES"` и `bastille_enable="YES"` в
`/etc/rc.conf` — вывод проверки не попал в переписку. Мост и форвардинг на
снимке 2026-11-06 были подняты вручную, так что вопрос сохраняется: переживут
ли они перезагрузку. Проверяется переснимком `rc.conf` с ноды.

*(Дальше по плану — День 4: Bastillefile, затем Дни 5–7: аналитика.)*

## День 4 — Bastillefile: шаблон типового веб-сервиса (2026-11-28)

**Цель:** описать сервис декларативно — файлом `Bastillefile` в каталоге шаблона, —
применить его к jail'у и получить тот же результат, что и ручная настройка из Дня 3.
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

## День 5 — PostgreSQL и Metabase в отдельных jail'ах (2026-11-29)

**Цель:** поднять два jail'а аналитики — `pg` (`10.10.10.20`) и `metabase`
(`10.10.10.21`) — и связать их так, чтобы Metabase работала поверх нашей БД.

План дня — в [`10-analytics-plan.md`](./10-analytics-plan.md) → «Архитектура».

### Шаги 1–2. Оба jail'а — через шаблоны

В отличие от Дня 3, где jail `web` создавался ручной командой, здесь оба
сервиса подняты **шаблонами** — то есть сразу декларативно. Шаблоны в
репозитории: [`templates/pg/Bastillefile`](./templates/pg/Bastillefile),
[`templates/metabase/Bastillefile`](./templates/metabase/Bastillefile) и
[`templates/metabase/metabase.conf`](./templates/metabase/metabase.conf) — в
репозитории они **с плейсхолдерами вместо паролей**.

**Шаблон `pg`:**

```
# --- Права jail'а: System V IPC для shared memory PostgreSQL ---
CONFIG set allow.sysvipc 1
RESTART

# --- Установка пакетов ---
CMD pkg install -y postgresql17-server postgresql17-client postgresql17-contrib

# --- Инициализация и первый старт ---
SYSRC postgresql_enable="YES"
CMD service postgresql initdb
CMD service postgresql start

# --- Создание пользователя и базы для Metabase ---
CMD su - postgres -c "psql -c \"CREATE USER metabase WITH PASSWORD '...'\""
CMD su - postgres -c "psql -c \"CREATE DATABASE metabase OWNER metabase;\""
CMD su - postgres -c "psql -d metabase -c \"CREATE EXTENSION IF NOT EXISTS citext;\""

# --- Открытие сетевого доступа для подсети 10.10.10.0/24 ---
CMD sed -i '' "s/^#listen_addresses = 'localhost'/listen_addresses = '*'/" /var/db/postgres/data17/postgresql.conf
CMD sh -c 'echo "host    metabase        metabase        10.10.10.0/24           scram-sha-256" >> /var/db/postgres/data17/pg_hba.conf'

# --- Перезапуск для применения сетевых настроек ---
CMD service postgresql restart
```

**Шаблон `metabase`:**

```
# --- Права jail'а для работы JVM (OpenJDK) ---
CONFIG set mount.procfs 1
CONFIG set mount.fdescfs 1
RESTART

# --- Установка пакета ---
CMD pkg install -y metabase

# --- Конфигурация подключения к PostgreSQL (10.10.10.20) ---
CP metabase.conf /usr/local/etc/metabase.conf
RENDER /usr/local/etc/metabase.conf

# --- Имя jail'а в /etc/hosts внутри jail'а ---
CMD sh -c 'echo "10.10.10.21 metabase" >> /etc/hosts'

# --- Лимиты ресурсов jail'а ---
LIMITS add memoryuse 4G
LIMITS add maxproc 256

# --- Автозапуск и старт сервиса ---
SYSRC metabase_enable="YES"
CMD service metabase start
```

**Конфигурация приложения** (`templates/metabase/metabase.conf`):

```
MB_DB_TYPE=postgres
MB_DB_DBNAME=metabase
MB_DB_PORT=5432
MB_DB_USER=metabase
MB_DB_PASS=<пароль>
MB_DB_HOST=10.10.10.20
JAVA_OPTS="-Xmx3g"
```

Три решения, которые здесь приняты:

- **метабаза самого Metabase лежит в нашей БД**, а не во встроенной H2 —
  значит, снапшот jail'а `pg` = снапшот метабазы (пользователи, вопросы,
  дашборды), и пересоздание jail'а `metabase` их не уносит;
- **`listen_addresses = '*'` + правило в `pg_hba.conf`** — PostgreSQL слушает на
  всех адресах jail'а, а доступ ограничен подсетью jail'ов и `scram-sha-256`;
  из интернета до `10.10.10.20:5432` маршрута нет, `rdr` для него не заведён;
- **`-Xmx3g` и `memoryuse 4G`** — на 8 ГБ ноды JVM, PostgreSQL и ZFS ARC
  должны уместиться; см. «Ресурсы» в плане аналитики.

### Шаг 3. Связь между jail'ами: правило PF не понадобилось

**Наблюдение:** правила в `pf.conf` для связки `metabase → pg:5432` **не
добавлялись, и связь работает**.

Причина оказалась важнее, чем сам факт: **трафик между jail'ами в одном
мосте идёт по L2 и не попадает в inet-фильтр хоста**. Оба jail'а в подсети
`10.10.10.0/24`, поэтому кадр от `metabase` к `pg` уходит напрямую по
MAC-адресу соседа: мост пересылает его между портами (epair'ами), и в
IP-стек хоста пакет не заходит. Inet-правила PF (`pass in on bridge0 ...`) к
таким кадрам не применяются — для L2-кадров у PF есть отдельная секция
ethernet-правил, которой мы не пользуемся.

Отсюда три следствия, которые меняют план:

| Следствие | Что делать |
|---|---|
| **Правило для `metabase → pg:5432` не нужно и не поможет** | Не добавляем. Оно всё равно не применилось бы к L2-трафику |
| **Изоляция jail↔jail в одном мосте не работает** | `web` увидит и `pg`, и `metabase`. Ограничение доступа к PostgreSQL — только `pg_hba.conf` (подсеть jail'ов + пароль) |
| **Если изоляция нужна настоящая** | Развести jail'ы **по разным мостам и подсетям** — тогда трафик между ними маршрутизируется хостом и попадает под inet-правила. Либо Ethernet-правила PF по MAC-адресам |

**NAT при этом не ломается**: трафик jail → интернет идёт через шлюз
`10.10.10.1`, то есть маршрутизируется хостом, попадает под inet-правила и
натится в `172.16.0.5` — как и раньше.

Подробный разбор — в [`03-vnet-and-network.md`](./03-vnet-and-network.md) →
«Про `net.link.bridge.pfil_*`».

### Шаг 4. Что требует проверки

Вывода терминала по шагам 1–2 в переписку не попал, поэтому фиксируем, что
нужно подтвердить на ноде:

```sh
# 1. подключение Metabase к нашей БД (если MB_DB_PASS в metabase.conf отличается
#    от пароля, заданного CREATE USER, — Metabase молча останется на H2)
sudo bastille cmd metabase psql "postgresql://metabase:<пароль>@10.10.10.20:5432/metabase" -c "select 1"

# 2. состояние PostgreSQL
sudo bastille cmd pg service postgresql status
sudo bastille cmd pg psql -U postgres -c "select count(*) from pg_hba_file_rules where error is not null"

# 3. состояние jail'ов и памяти
sudo bastille list
sudo bastille limits metabase list
sudo swapinfo -s
```

Отдельно — **пароль базы засветился в переписке и в шаблонах на ноде**. Для
учебного стенда это не катастрофа, но пароль стоит сменить, а в репозиторий
класть шаблоны **с плейсхолдерами** (так и сделано).

### Шаг 5. Доступ снаружи — reverse-proxy через jail `nginx` (выполнен 2026-11-30)

План — в [`10-analytics-plan.md`](./10-analytics-plan.md) → «Доступ снаружи»,
восемь шагов: TLS-сертификат, доверие на Mac, имя хоста, сертификат в jail,
конфигурация nginx, правило PF, проверки, откат.

**Сделано:** выпущен отдельный X.509 CA (наш SSH-CA для TLS непригоден — см.
грабли), сертификат для `hlebushki.lab.sel` с цепочкой, корень добавлен в
macOS Keychain, nginx в jail `web` настроен на 443 с проксированием на
`10.10.10.21:3000`, в `pf.conf` добавлены `rdr` и `pass` для 443.

**Результат:** страница настройки Metabase открывается по HTTPS и приглашает к
первичной настройке — то есть вся цепочка работает: клиент → публичный IP:443 →
`rdr` → nginx в jail `web` → Metabase в jail `metabase` → PostgreSQL в jail `pg`.

**Грабли, которые пришлось разобрать по ходу: кириллица в сертификате.** CN был
задан по-русски, и в macOS отображался как «Ð¥Ð»ÐµÐ±ÑƒÑˆÐµÐº» вместо
«Хлебушек».

Причина (проверено экспериментально на openssl 4.1.0): без флага `-utf8` openssl
кодирует не-ASCII символы subject как UTF8String **без** флага UTF8Subject, и
получатели читают их как Latin-1 — отсюда «Ð¥Ð»ÐµÐ±ÑƒÑˆÐµÐº»:

```
$ openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
    -subj "/CN=Хлебушек Lab TLS CA/O=lab.sel" ...        # без -utf8
$ openssl x509 -in t1.crt -noout -subject
subject=CN=Ð¥Ð»ÐµÐ±ÑƒÑˆÐµÐº Lab TLS CA, O=lab.sel      # мусор

$ openssl req -x509 -utf8 ...                            # с -utf8
$ openssl x509 -in t2.crt -noout -subject
subject=CN=Хлебушек Lab TLS CA, O=lab.sel                 # корректно
```

Эквивалент в конфиге — `utf8 = yes` в секции `[req]` (плюс
`string_mask = utf8only`, если нужно UTF8String во всех полях subject).

**Второе ограничение того же семейства:** DNS-имена в `subjectAltName` — только
ASCII (RFC 5280, `dNSName` — это IA5String). Кириллическое доменное имя
записывается только в Punycode (`xn--90ahbub4ck2a.xn--80ac2a.xn--e1amq`); openssl
такое имя принял бы молча, а браузер не распознал бы. Наш домен латинский, так
что здесь вопрос не острый — но знать надо.

Практическое правило для серверных сертификатов:

| Поле | Что писать |
|---|---|
| CN корневого CA | название организации по-русски — **только с `-utf8`** |
| CN серверного сертификата | **имя хоста латиницей** (`hlebushki.lab.sel`) — браузер сверяет именно его |
| O серверного сертификата | название организации, можно по-русски — с `-utf8` |
| SAN `DNS:` | только ASCII или Punycode |
| SAN `IP:` | публичный IP ноды, если хотим проверку и по адресу |

## День 6 — Схема данных и генератор

*(заполняется)*

План дня — в [`10-analytics-plan.md`](./10-analytics-plan.md) → раздел 2 «Структура
данных» и раздел 3 «Генерация данных». Коротко:

- **схема** — звёздная модель: 8 справочников и 3 факта, с первичными и внешними
  ключами, `UNIQUE` на бизнес-ключи и ER-диаграммой в Mermaid;
- **добавлены** `dim_position` (trainee / cashier / senior) и расширен
  `dim_cashier` — `position_id`, `hired_date`, `is_active`;
- **SCD Type 2** на `dim_store`, `dim_cashier` и `dim_product`: версии с
  `valid_from` / `valid_to` / `is_current` / `status`, факты ссылаются на id
  версии, действовавшей на дату факта. События: ремонт и реновация точек,
  закрытие `ST-06` по штрафам, повышения и переводы кассиров, увольнения,
  повышение цен с 2026-05-01 и вывод позиции из ассортимента;
- **витрины агрегируют по бизнес-ключу** (`store_code`, `cashier_code`,
  `product_sku`), а не по id версии — иначе сравнение год-к-году не соединилось
  бы: у точки до и после ремонта разные id версий;
- **витрины** — `mv_sales_daily`, `mv_sales_period` (с дельтой год-к-году
  внутри), `mv_basket`, `mv_basket_mix`, `mv_product_popularity`,
  `mv_cashier_rating` (рейтинг кассиров на оконных функциях, атрибуты сотрудника
  берутся на дату чека) и четыре представления `v_yoy_day` / `v_yoy_dow` /
  `v_yoy_week` / `v_yoy_month`;
- **генератор** — Python, только стандартная библиотека, фиксированный seed;
  позиции из меню по ценам из меню, вымышленные кассиры, скидок и бонусов нет;
- **загрузка** — `COPY` в порядке внешних ключей: сначала справочники, потом факты.

План дня — в [`10-analytics-plan.md`](./10-analytics-plan.md) → «Структура данных»
и «Генерация данных». Коротко: 3 куста и 10 точек; меню из публичного меню сети
пекарен (10 категорий, ~53 позиции, реальные ценовые уровни); справочники +
факты чеков, позиций и платежей; витрины `mv_sales_daily`, `mv_basket`,
`mv_basket_mix`; генератор на Python с фиксированным seed за март–май 2025 и
2026. Чеки — с вымышленными кассирами, позиции — из меню по ценам из меню.
**Скидок и бонусов нет** — под них и колонок в схеме не заводим. CSV
не версионируется.

## День 7 — Отчёты в Metabase

*(заполняется)*

План дня — в [`10-analytics-plan.md`](./10-analytics-plan.md) → «Отчёты».
Коротко: шесть вопросов и дашборд поверх витрин — продажи по кустам 2025 vs
2026, структура ассортимента, **наполненность чека**, состав чека по
категориям, способы оплаты, топ позиций. Критерий приёмки — цифра в BI
совпадает с прямым SQL.
## День 8 — Переносимость arm64 ↔ amd64

*(заполняется)*

## День 9 — Изоляция, снапшоты и клоны

*(заполняется)*

## День 10 — bhyve с Debian

*(заполняется)*

## День 11 — Бенчмарк jail vs bhyve

*(заполняется)*

## День 12 — Финальный шаблон и автоматизация

*(заполняется)*

