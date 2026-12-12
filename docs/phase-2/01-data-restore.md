# День 1 — Восстановление данных с реплики

**Дата:** 2026-10-30 · **Статус:** выполнен

## Контекст

`fbsd-3-sel` стала master'ом, но данных на ней нет: они остались на реплике
`fbsd-2-sel`, а путь к ней шёл через выбывшую `fbsd-1-sel`. День уходит на то,
чтобы вернуть стенду рабочее состояние.

Технологии дня: jump-host по SSH-сертификатам, `zfs send`/`zfs receive`,
сервисный ключ репликации, CRL, скрипт репликации.

## Шаги


### 1.1. `fbsd-3-sel` становится jump-host'ом для `fbsd-2-sel`

С этого момента `fbsd-2-sel` снова доступна:

```sh
ssh -J fbsd-3-sel avalok11@fbsd-2-sel.lab.sel
```

### 1.2. Восстановление данных с реплики

Поток идёт **с** `fbsd-2-sel` **на** `fbsd-3-sel`. Отправлять будет админская
учётка `avalok11` через `sudo` — сервисная `zfs-repl` на `fbsd-2-sel` умеет только
принимать (`force-command` = `zfs receive`), а для разового DR-восстановления
поднимать отдельный сервисный аккаунт с правом `zfs send` избыточно.

**Предусловие на новом master'е:** датасет `zroot/tank` должен существовать —
иначе `zfs receive` не сможет создать в нём `zroot/tank/data`.

```sh
ssh fbsd-3-sel 'zfs list zroot/tank' || \
  ssh fbsd-3-sel 'sudo zfs create zroot/tank && sudo zfs set compression=lz4 atime=off zroot/tank'
```

И поток — с Mac M4, двумя SSH-сессиями:

```sh
ssh -J fbsd-3-sel avalok11@fbsd-2-sel.lab.sel \
    'sudo -n zfs send -R zroot/tank/repl@repl-5' \
  | ssh avalok11@fbsd-3-sel.lab.sel \
    'sudo -n zfs receive zroot/tank/data'
```

- `-R` — переносим не только состояние, но и снапшоты и свойства датасета. При
  восстановлении это правильнее; обычный `zfs send` переносит только срез на
  момент снапшота.
- `sudo -n` — без пароля (нужен NOPASSWD на этих нодах). Если пароль запрашивается,
  добавь `-t` к ssh и введи его.
- Приёмник — `zroot/tank/data`: имя берётся из команды, а не из потока, поэтому
  в ZFS-дереве нового master'а датасет называется правильно.

Проверка:

```sh
# на fbsd-3-sel
zfs list -t all -o name,used,mountpoint | grep -E 'tank/(data|repl)'
zfs list -t snapshot -o name -r zroot/tank/data
ls -l /zroot/tank/data
```

Ожидание: снапшоты `repl-1..repl-5` и файлы на месте. Файлы лежат не в корне
датасета, а в двух подкаталогах — так было на `fbsd-1-sel`, и `zfs send -R`
переносит структуру как есть:

```sh
find /zroot/tank/data/test -type f | wc -l        # ожидается 100
find /zroot/tank/data/repl-test -type f | wc -l   # ожидается 14
```

Если снапшоты не перенеслись — создаём недостающие заново, они нам нужны как
цепочка для инкрементов.

### 1.3. Смена сервисного ключа репликации

> **Фактически (2026-10-30): ротации не было.** Приватный ключ `zfs_repl`
> **не потерян** — он сохранился в бэкапе (KeePassXC, см. `config/README.md`),
> поэтому на новый master'е он просто переиспользован: тот же приватный ключ,
> тот же сертификат, тот же principal. Отзывать нечего — старый ключ не
> «потерян», он переехал на другую ноду. CRL не пересобирался.
>
> Ниже — процедура на случай, если бы ключ действительно был утерян. Она
> остаётся в силе: именно на неё напоролись бы при реальной ротации.

Старый приватный ключ потерян вместе с нодой. Выпускаем новый — CA жив.

```sh
# на fbsd-3-sel — новый ключ
# -N "" обязателен: без него ssh-keygen спросит passphrase и зависнет.
# У сервисного ключа пароля быть не должно — скрипт репликации работает
# без участия человека (из cron в Фазе 4).
ssh fbsd-3-sel 'sudo install -d -m 700 /root/.ssh && \
    sudo ssh-keygen -t ed25519 -N "" -f /root/.ssh/zfs_repl -C "zfs-repl@fbsd-3-sel"'

# публичный ключ — на CA (файл лежит в /root, поэтому читаем через sudo)
ssh fbsd-3-sel 'sudo cat /root/.ssh/zfs_repl.pub' \
  | ssh fbsd-ca-sel 'cat > /tmp/zfs_repl.pub'

# на CA — подписать: principal тот же, каталог хранения ДРУГОЙ
ssh fbsd-ca-sel 'sudo /usr/local/sshca/scripts/sign-user-cert.sh \
    /tmp/zfs_repl.pub zfs-repl +52w zfs_repl_3'

# забрать сертификат (каталог CA — 700, поэтому читаем через sudo)
ssh fbsd-ca-sel 'sudo cat /usr/local/sshca/users/zfs_repl_3/zfs_repl-cert.pub' \
  > /tmp/zfs_repl-cert.pub

# положить на ноду РЯДОМ с приватным ключом
scp /tmp/zfs_repl-cert.pub fbsd-3-sel:/tmp/zfs_repl-cert.pub
ssh fbsd-3-sel 'sudo cp /tmp/zfs_repl-cert.pub /root/.ssh/zfs_repl-cert.pub && \
    sudo chmod 600 /root/.ssh/zfs_repl /root/.ssh/zfs_repl-cert.pub && \
    rm -f /tmp/zfs_repl-cert.pub'
```

> **Почему каталог `zfs_repl_3`, а не `zfs_repl`.** `sign-user-cert.sh` копирует
> публичный ключ в каталог CA **только если там ещё нет файла с таким именем**, а
> подписывает всегда **файл из каталога**, а не переданный. Старый ключ лежит в
> `users/zfs_repl/zfs_repl.pub`, поэтому повторная подпись с тем же именем тихо
> выпустила бы сертификат **на старый ключ** — новый приватный ключ ему не
> соответствует, и вход на реплику упал бы с невнятной ошибкой. Новый каталог
> `zfs_repl_3` отделяет поколения ключей. Скрипт теперь падает с понятной ошибкой,
> если в каталоге лежит другой ключ под тем же именем.

**Отозвать старый сертификат.** Иначе старый ключ (если он ещё где-то есть) продолжит
работать до конца TTL — 52 недели.

```sh
# на CA — старый ключ лежит в каталоге zfs_repl
ssh fbsd-ca-sel 'sudo /usr/local/sshca/scripts/revoke-ssh.sh user zfs_repl zfs_repl'

# --- раздать обновлённый CRL на ноды ---
# Путь на всех нодах стенда одинаковый — /etc/ssh/ca/revoked_keys.
# Но сначала убеждаемся, что sshd читает именно его: RevokedKeys указывает
# путь, и файл, положенный не по нему, просто не будет загружен.
ssh fbsd-3-sel "sudo grep -h '^RevokedKeys' /etc/ssh/sshd_config.d/*.conf /etc/ssh/sshd_config"
ssh -J fbsd-3-sel fbsd-2-sel "sudo grep -h '^RevokedKeys' /etc/ssh/sshd_config.d/*.conf /etc/ssh/sshd_config"
# ожидаем в обоих случаях: RevokedKeys /etc/ssh/ca/revoked_keys

# CRL — через Mac: scp между двумя удалёнными хостами требует -3,
# а хоп через локальную машину работает всегда
scp fbsd-ca-sel:/usr/local/sshca/revoked/revoked_keys /tmp/revoked_keys
scp /tmp/revoked_keys fbsd-3-sel:/tmp/revoked_keys
scp /tmp/revoked_keys fbsd-2-sel:/tmp/revoked_keys

ssh fbsd-3-sel "sudo cp /tmp/revoked_keys /etc/ssh/ca/revoked_keys && \
    sudo chmod 644 /etc/ssh/ca/revoked_keys && rm -f /tmp/revoked_keys && \
    sudo service sshd restart"

# то же — на реплику, там сертификаты zfs-repl и проверяются
ssh -J fbsd-3-sel fbsd-2-sel "sudo cp /tmp/revoked_keys /etc/ssh/ca/revoked_keys && \
    sudo chmod 644 /etc/ssh/ca/revoked_keys && rm -f /tmp/revoked_keys && \
    sudo service sshd restart"
```

Отзыв старого ключа **не затрагивает новый**: CRL хранит публичные ключи, а у нового
сертификата другой ключ.

> **Проверить, что CRL вообще читается.** Если sshd не может прочитать файл по
> `RevokedKeys`, он не сможет и отклонить отозванный сертификат — то есть
> отзыв будет выглядеть как успешный, а работать не будет. После рестарта sshd
> проверь в логе, что CRL прочитан:
>
> ```sh
> ssh fbsd-3-sel 'sudo grep -i "revok" /var/log/auth.log | tail -5'
> ```

### 1.4. Обновить `from=` на реплике

`fbsd-3-sel` получила приватный адрес **`172.16.0.5`**, а ограничение на реплике
по-прежнему `from="172.16.0.2"` — адрес выбывшего `fbsd-1-sel`. Пока это так,
репликация с нового master'а **отвергается**: sshd на `fbsd-2-sel` найдёт строку
в principals-файле, но `from=` не совпадёт, и доступ будет закрыт.

```sh
# на fbsd-2-sel
sudo sed -i '' 's/from="172.16.0.2"/from="172.16.0.5"/' /etc/ssh/auth_principals/zfs-repl
sudo service sshd reload
```

**Почему не оставляем оба адреса.** Можно написать `from="172.16.0.2",from="172.16.0.5"`
(в OpenSSH список через запятую в одном `from=` означает «совпадение с любым из
них»). Тогда реплику сможет наполнять и `fbsd-1-sel`, когда вернётся, — но это
**два master'а на одну реплику**, а значит риск расхождения данных: две ноды
делают снапшоты, инкременты перестают быть линейной цепочкой, `zfs receive`
начнёт отвергать потоки.

Правильнее держать **одного** источника репликации. Сейчас это `fbsd-3-sel`.
Когда `fbsd-1-sel` вернётся, вопрос «кто источник» решается осознанно, а не тем,
что адрес случайно остался в списке. Варианты — в разделе «Сценарий возвращения».

> **Фактически (2026-10-30) оставлены оба адреса:**
> `from="172.16.0.2,172.16.0.5"`. Для текущего состояния стенда это рабочее
> решение — `fbsd-1-sel` не запускается и в реплику не пишет. Но адрес
> `172.16.0.2` остаётся в списке, и **тот же сервисный ключ** теперь лежит на
> новом master'е: если `fbsd-1-sel` вернётся и запустит репликацию со своим
> `zfs_replication.sh`, на реплике окажется **два источника с одним ключом** —
> ровно тот сценарий, от которого предостерегает абзац выше.
>
> Сделать правильно: убрать `172.16.0.2` из списка, когда `fbsd-1-sel` вернётся
> и её роль будет определена. Пока она мертва — не срочно, но и не «навсегда».

> **Адрес в `from=` — проверять глазами.** `from=` сравнивается посимвольно с
> адресом источника подключения, и несовпадение не даёт внятной ошибки:
> sshd просто откажет в аутентификации, а скрипт репликации — молча упадёт на
> `Permission denied (publickey)`. Опечатка в одной цифре (`172.6.0.5` вместо
> `172.16.0.5`) выглядит безобидно, но закрывает доступ целиком.
>
> После правки — **проверка, что адрес в файле именно тот**:
>
> ```sh
> ssh fbsd-2-sel 'sudo cat /etc/ssh/auth_principals/zfs-repl'
> ```
>
> И живая проверка с master'а — до того, как пустой прогон скрипта будет
> выглядеть как «всё прошло»:
>
> ```sh
> ssh fbsd-3-sel 'sudo ssh -i /root/.ssh/zfs_repl -o BatchMode=yes zfs-repl@172.16.0.4 true < /dev/null'
> ```
>
> Ожидание — не `Permission denied`, а ошибка ZFS про невалидный поток: это
> значит, что аутентификация прошла и `force-command` подставил `zfs receive`.

### 1.5. Восстановить маркер репликации

На новом master'е нет файла-маркера. Без него скрипт сделает **полную** отправку —
это безопасно, но тяжелее. Лучше посеять маркер тем снапшотом, который реплика уже
приняла:

```sh
# на fbsd-3-sel
sudo install -d -m 700 /var/db/zfs-replication
echo "zroot/tank/data@repl-5" | sudo tee /var/db/zfs-replication/last-snapshot
```

Значение берём **из фактического состояния реплики**, а не по памяти:

```sh
# на fbsd-2-sel
zfs list -t snapshot -o name -r zroot/tank/repl | tail -1
```

### 1.6. Установить скрипт репликации на новый master

Скрипт живёт в репозитории (`docs/phase-1/zfs-replication.sh`) и на `fbsd-1-sel`
стоял в `/usr/local/sbin/`. На новой ноде его нет — без него шаг 1.7 не запустится.

```sh
# с Mac M4 — положить скрипт на ноду
scp docs/phase-1/zfs-replication.sh fbsd-3-sel:/tmp/zfs-replication.sh
ssh fbsd-3-sel 'sudo install -m 755 /tmp/zfs-replication.sh /usr/local/sbin/zfs-replication.sh && \
    rm -f /tmp/zfs-replication.sh && ls -l /usr/local/sbin/zfs-replication.sh'
```

Проверить, что скрипт на месте и в нём правильные пути (master сменился, реплика
осталась прежней):

```sh
ssh fbsd-3-sel 'sudo grep -E "^(DATASET|REPLICA|KEY|STATE)=" /usr/local/sbin/zfs-replication.sh'
```

Ожидается:

```
DATASET="zroot/tank/data"
REPLICA="zfs-repl@172.16.0.4"
KEY="/root/.ssh/zfs_repl"
STATE="/var/db/zfs-replication/last-snapshot"
```

`DATASET` и `REPLICA` менять не нужно — нода стала master'ом с тем же набором
датасетов, реплика та же. А вот `KEY` теперь указывает на **новое** поколение
ключа, а `from=` на реплике — на новый адрес master'а (шаги 1.3 и 1.4).

### 1.7. Проверка сквозного цикла

```sh
# на fbsd-3-sel
zfs snapshot zroot/tank/data@repl-6
sudo /usr/local/sbin/zfs-replication.sh

# на fbsd-2-sel — через новый jump-host
ssh -J fbsd-3-sel avalok11@fbsd-2-sel.lab.sel \
    "zfs list -t snapshot -o name -r zroot/tank/repl"
```

Ожидание: `zroot/tank/repl@repl-6` появился. Это подтверждает весь цикл: новый
master → сервисный ключ → force-command → `zfs allow` → приём на реплике.

---


## Результат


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


## Грабли

#### Подводные камни Дня 1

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


## Артефакты

- Восстановленный `zroot/tank/data` со снапшотами `repl-1..repl-6`
- Скрипт репликации в `/usr/local/sbin/` на новом master'е

## Приёмка (тестирование)

- [x] `fbsd-3-sel` работает как jump-host к `fbsd-2-sel`
- [x] Данные восстановлены с реплики: `zroot/tank/data` со снапшотами `repl-1..repl-6`
- [x] Маркер репликации содержит `zroot/tank/data@repl-6`
- [x] Сквозной цикл репликации проверен: `@repl-6` принят репликой
- [ ] Убрать `172.16.0.2` из `from=`, когда определится роль `fbsd-1-sel`
