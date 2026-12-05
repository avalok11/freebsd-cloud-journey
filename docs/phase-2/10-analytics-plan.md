# Дни 5–7 Фазы 2 — аналитика на FreeBSD: PostgreSQL + Metabase в jail'ах

**Цель:** довести учебный стенд до работающей аналитической связки — база данных
PostgreSQL и BI-инструмент Metabase, развёрнутые **в отдельных jail'ах**, с
загруженными данными о продажах сети пекарен и несколькими отчётами.

**Бренд в данных — вымышленный: «Хлебушек».** Настоящее название сети в
учебном проекте не используется: синтетические цифры не должны выглядеть как
реальная отчётность реальной компании, а учебный репозиторий публичный.

**Решения, принятые при планировании (2026-11-28):**

| Вопрос | Решение | Почему |
|---|---|---|
| Проект | Учебный, всё в публичном репозитории | Данные синтетические, ПД нет |
| Где разворачиваем | Два jail'а на `fbsd-3-sel` (172.16.0.5) | Хост уже настроен под jails; отдельная нода Selectel недоступна — ресурсы в дефиците |
| Место в плане | **Дни 5–7**, сразу после Bastillefile | Задача срочная; зависимостей от более поздних дней нет — см. «Почему можно поставить сюда» |
| CSV | Генератор в репозитории, сам CSV **не версионируем** | 150–200 МБ в публичном git — плохая идея; генератор с фиксированным seed воспроизводит набор побайтно |
| Скидки и бонусы | **Не моделируем** | Упрощает и делает данные проверяемыми; вернутся отдельной задачей, когда понадобится |
| Кассиры | **Вымышленные**, генерируются | Персональных данных в учебном проекте быть не должно |

---

## Почему аналитику можно поставить на Дни 5–7

Зависимости проверены по плану фазы:

| День | Что нужно от предыдущих | Нужно ли это аналитике |
|---|---|---|
| 3 — jail с VNET, PF, NAT | сеть jail'ов `10.10.10.0/24`, правила PF | **да** — это и есть база |
| 4 — Bastillefile | шаблонизация сервисов | **да** — jail'ы `pg` и `metabase` описываются Bastillefile'ами |
| 8 — переносимость arm64↔amd64 | — | нет |
| 9 — изоляция, снапшоты, клоны | ≥2 jail'а | нет, но **проверка изоляции после аналитики богаче**: их будет три, и один с точечным исключением |
| 10 — bhyve | — | нет |
| 11 — бенчмарк | bhyve | нет |
| 12 — финальный шаблон | всё | нет, но шаблон включит и `pg`/`metabase` |

То есть сдвиг ничего не ломает, а даёт два выигрыша:

- **переносимость** теперь проверяет не только nginx, но и связку «PostgreSQL +
  Metabase» — а это куда интереснее: Metabase на arm64 требует `openjdk21` для
  aarch64, PostgreSQL — свой пакет, и оба надо поднять в jail'е на M4;
- **изоляция** проверяется на трёх jail'ах одновременно, и видно, что точечное
  исключение `metabase → pg:5432` не открывает остальные пути.

Нумерация Дней 5–12 после сдвига:

| День | Тема |
|---|---|
| 5 | PostgreSQL и Metabase в отдельных jail'ах |
| 6 | Схема данных и генератор |
| 7 | Отчёты в Metabase |
| 8 | Переносимость arm64 ↔ amd64 |
| 9 | Изоляция, снапшоты и клоны |
| 10 | bhyve с Debian |
| 11 | Бенчмарк jail vs bhyve |
| 12 | Финальный шаблон и автоматизация |

---

## 1. Архитектура

### 1.1. Топология

```
fbsd-3-sel (172.16.0.5, FreeBSD 15.1 amd64, 4 vCPU 2.2–2.4 ГГц, 8 ГБ RAM)
│
├── хост
│   ├── bridge0  10.10.10.1/24        шлюз для jail'ов (День 3)
│   ├── vtnet0   172.16.0.5/16        физический интерфейс, NAT наружу
│   └── PF: nat для 10.10.10.0/24, правило для связи metabase → pg
│
└── jail'ы (VNET, все в сети 10.10.10.0/24)
    ├── web       10.10.10.10   nginx            (День 3)
    ├── pg        10.10.10.20   PostgreSQL 17    (День 5)
    └── metabase  10.10.10.21   Metabase, :3000  (День 5)

поток: Metabase (10.10.10.21) ──TCP 5432──▶ PostgreSQL (10.10.10.20)
поток: браузер на Mac ──ssh -L──▶ Metabase :3000
```

**Два jail'а, а не один.** У PostgreSQL и Metabase разные профили требований:
PostgreSQL хочет `allow.sysvipc` (общая память) и ZFS-датасет под `pgdata`,
Metabase — JVM с heap под гигабайт и отдельный каталог данных. Смешивать их в
одном jail'е — значит получить общий аварийный домен: OOM JVM уронит и базу.
Разделение даёт и учебный результат: два изолированных сервиса на одной ноде.

### 1.2. Jail `pg` — PostgreSQL

Jail создаётся **шаблоном** — [`templates/pg/Bastillefile`](./templates/pg/Bastillefile)
(на ноде: `/usr/local/bastille/templates/pg/Bastillefile`):

```sh
sudo bastille create -B --gateway 10.10.10.1 pg 15.1-RELEASE 10.10.10.20/24 bridge0
sudo bastille template pg /usr/local/bastille/templates/pg --arg PG_PASSWORD='<пароль>'
```

Что делает шаблон:

- `CONFIG set allow.sysvipc 1` + `RESTART` — PostgreSQL требует общую память
  System V; без этого `initdb` падает с `could not create shared memory segment:
  Function not implemented`;
- ставит `postgresql17-server`, `postgresql17-client`, `postgresql17-contrib`;
- `SYSRC postgresql_enable="YES"`, `initdb`, старт;
- создаёт пользователя и базу для Metabase, расширение `citext`;
- `listen_addresses = '*'` — PostgreSQL слушает на всех адресах jail'а;
- правило в `pg_hba.conf`: `host metabase metabase 10.10.10.0/24 scram-sha-256` —
  доступ разрешён **только** из подсети jail'ов.

### 1.3. Jail `metabase` — Metabase

Шаблон — [`templates/metabase/Bastillefile`](./templates/metabase/Bastillefile),
конфигурация приложения — [`templates/metabase/metabase.conf`](./templates/metabase/metabase.conf):

```sh
sudo bastille create -B --gateway 10.10.10.1 metabase 15.1-RELEASE 10.10.10.21/24 bridge0
sudo bastille template metabase /usr/local/bastille/templates/metabase --arg MB_DB_PASS='<пароль>'
```

Что делает шаблон:

- `CONFIG set mount.procfs 1` и `mount.fdescfs 1` + `RESTART` — JVM нужны `/proc`
  и файловые дескрипторы извне jail'а;
- ставит пакет `metabase` (порт FreeBSD `databases/metabase` тянет OpenJDK);
- `CP metabase.conf /usr/local/etc/metabase.conf` + `RENDER
  /usr/local/etc/metabase.conf` — конфигурация приложения. **Порядок важен:**
  `CP` копирует файл как есть, а `RENDER` подставляет `${MB_DB_PASS}` уже внутри
  jail'а (`sed -i` с `ARG_REPLACEMENTS`). В репозитории в файле — имя
  переменной, в jail'е после RENDER — настоящий пароль;
- добавляет `10.10.10.21 metabase` в `/etc/hosts` внутри jail'а;
- `LIMITS add memoryuse 4G`, `LIMITS add maxproc 256`;
- `SYSRC metabase_enable="YES"` + старт сервиса.

**Ограничение, которое надо знать заранее.** Графики в PDF и письма-уведомления
с вложениями требуют GraalVM, а GraalVM на BSD OpenJDK не поддерживается —
Metabase это признаёт в своём форуме. То есть: дашборды на экране работают,
экспорт в PDF и рассылка писем с картинками — нет.

**Метабаза Metabase хранится в НАШЕЙ БД**, а не во встроенной H2 — это задано
в `metabase.conf` (`MB_DB_TYPE=postgres`). Практическое следствие: снапшот
jail'а `pg` — это снапшот и метабазы Metabase (пользователи, вопросы,
дашборды). При пересоздании jail'а `metabase` дашборды не теряются.


### 1.4. Доступ к Metabase — с Мака через SSH-туннель

Да, после поднятия туннеля отчёты видны в браузере на Маке как обычный
локальный сайт:

```sh
ssh -L 3000:10.10.10.21:3000 <user>@<публичный-IP-ноды>
# в браузере: http://localhost:3000
```

Если в `~/.ssh/config` есть алиас `fbsd-3-sel` — можно короче:
`ssh -L 3000:10.10.10.21:3000 fbsd-3-sel`.

Туннель поднимается на стороне Мака, наружу (в интернет) ничего не
открывается: Metabase остаётся недоступным извне. Тот же приём, которым мы
ходим на `fbsd-2-sel` через jump-host.

Альтернатива — `rdr` на публичный IP в `pf.conf`. Тогда Metabase откроется из
интернета, что для учебного стенда избыточно: у него своя аутентификация, но
публиковать BI наружу без нужды не стоит. Решение: **по умолчанию туннель**,
`rdr` — осознанным отдельным шагом.

### 1.5. Связь между jail'ами: правило PF не нужно и не поможет

Изначально план предполагал точечное правило для связки БД↔BI:

```pf
# Metabase ходит в PostgreSQL: ровно одна связка, ровно один порт
pass in on $jail_if from 10.10.10.21 to 10.10.10.20 port 5432 keep state
```

**На Дне 5 (2026-11-29) выяснилось, что оно не нужно: связь работает и без него.**
Причина — L2-природа трафика между jail'ами в одном мосте: оба в подсети
`10.10.10.0/24`, кадр идёт напрямую по MAC-адресу соседа, минует IP-стек хоста
и не попадает под inet-правила PF. Подробный разбор — в
[`03-vnet-and-network.md`](./03-vnet-and-network.md) → «Про `net.link.bridge.pfil_*`».

Практические следствия:

- **правило в `pf.conf` для связки `metabase → pg:5432` не добавляем** — оно
  всё равно не применится к L2-трафику;
- **изоляция jail↔jail в одном мосте не работает**: `web` увидит и `pg`, и
  `metabase` так же, как и они видят друг друга. Доступ к PostgreSQL из
  ограничений на уровне jail'ов нет — ограничение только `pg_hba.conf`
  (подсеть jail'ов + scram-sha-256) и пароль;
- чтобы изоляция была настоящей, jail'ы надо **развести по разным мостам и
  подсетям** (тогда трафик между ними маршрутизируется хостом и попадает под
  inet-правила). Для нашей задачи связь БД↔BI нужна, поэтому оставляем плоскую
  L2-модель и фиксируем её как известное свойство;
- **NAT для jail'ов не ломается**: трафик jail → интернет идёт через шлюз
  `10.10.10.1`, то есть маршрутизируется хостом и попадает под inet-правила.


### 1.6. Ресурсы: 8 ГБ на всё

Нода апгрейжена 2026-11-28: было 4 ГБ / 2 vCPU, стало **8 ГБ / 4 vCPU
(2,2–2,4 ГГц)**. Фактические лимиты, заданные шаблонами:

| Компонент | Оценка |
|---|---|
| PostgreSQL (shared_buffers 128 МБ, 20 соединений) | ~300–400 МБ RSS |
| Metabase (JVM `-Xmx3g` из `metabase.conf`) | до ~3,5 ГБ RSS |
| jail `metabase`: `LIMITS add memoryuse 4G` | потолок 4 ГБ на весь jail |
| jail `web` + nginx | ~20 МБ |
| ZFS ARC (пул `zroot`, репликация) | до 2 ГБ |
| **bhyve с Debian** (День 10) | 1 ГБ + overhead |

Итого ~7 ГБ из 8 — **впритык, но сходится**. Три настройки обязательны:

- `vfs.zfs.arc_max` ограничить (2 ГБ вместо дефолта): ARC забирает память у
  PostgreSQL, и тот начинает сбрасывать страницы в swap;
- `-Xmx3g` в `metabase.conf` — дефолт JVM взял бы четверть RAM хоста;
- `LIMITS add memoryuse 4G` — «мягкая» стена для jail'а: при превышении JVM
  получит OOM раньше, чем хост уйдёт в swap. Жёсткий `rctl`-лимит памяти
  ставить нельзя: JVM убьётся сам по `OutOfMemoryError`.

Проверка после запуска:

```sh
sudo swapinfo -s
sudo bastille cmd metabase ps aux | head -3
```

### 1.7. Секреты не хранятся в репозитории

Пароль пользователя PostgreSQL и пароль подключения Metabase — секреты.
В репозитории шаблоны лежат **с плейсхолдерами**:

- `templates/pg/Bastillefile` — `ARG PG_PASSWORD`, значение передаётся при
  применении: `--arg PG_PASSWORD='...'`;
- `templates/metabase/Bastillefile` — `ARG MB_DB_PASS`;
- `templates/metabase/metabase.conf` — `MB_DB_PASS=CHANGE_ME`.

На ноде настоящие значения — в файлах шаблонов, и это единственное место, где
они лежат. В репозиторий (публичный) секреты не попадают никогда.

### 1.8. Доступ снаружи: reverse-proxy через jail `nginx` (план)

**Зачем.** Сейчас Metabase доступна с Мака только через SSH-туннель
(`ssh -L 3000:10.10.10.21:3000`). Для стенда удобнее отдать наружу **не сам
Metabase, а nginx** из jail'а `web` — с TLS и на стандартном порту 443.

**Цепочка запроса:**

```
клиент → <публичный IP ноды>:443
       → PF rdr          → 10.10.10.10:443   (nginx, jail web)
       → proxy_pass      → 10.10.10.21:3000  (Metabase)
       → JDBC            → 10.10.10.20:5432  (PostgreSQL)
```

Все внутренние переходы — L2 внутри моста `bridge0`, мимо PF (см. 1.5).
Наружу открывается только 443.

---

#### Шаг 1. TLS-сертификат: наш SSH-CA для этого не годится

**Наш CA — OpenSSH CA.** Он выпускает сертификаты формата
`ssh-ed25519-cert-v01@openssh.com` (`ssh-keygen -s /usr/local/sshca/host_ca`) —
это формат SSH, TLS-клиент его не понимает. Для HTTPS нужен **X.509-сертификат**,
то есть отдельный CA на openssl.

Значит, заводим **второй CA — TLS-CA** на той же ноде `fbsd-ca-sel`, в отдельном
каталоге (SSH-CA живёт в `/usr/local/sshca/`, TLS-CA положим в
`/usr/local/tlsca/`):

```sh
ssh fbsd-ca-sel            # через jump-host fbsd-3-sel
sudo mkdir -p /usr/local/tlsca && cd /usr/local/tlsca

# --- корневой CA (RSA 4096, срок 10 лет) ---
# -utf8 обязателен, если в CN кириллица: без него openssl кодирует не-ASCII
# символы subject как UTF8String БЕЗ флага UTF8Subject, и macOS с браузером
# читают их как Latin-1 — вместо «Хлебушек» показывается «Ð¥Ð»ÐµÐ±ÑƒÑˆÐµÐº».
# Эквивалент в конфиге — utf8 = yes в секции [req] (+ string_mask = utf8only).
sudo openssl req -x509 -utf8 -newkey rsa:4096 -sha256 -days 3650 -nodes \
  -keyout tlsca.key -out tlsca.crt \
  -subj "/CN=Хлебушек Lab TLS CA/O=lab.sel"

# --- ключ и CSR для nginx ---
# CN серверного сертификата = имя хоста (латиница), русское название
# организации — в O; -utf8 нужен и здесь.
sudo openssl req -utf8 -newkey rsa:2048 -nodes \
  -keyout hlebushki.lab.sel.key -out hlebushki.lab.sel.csr \
  -subj "/CN=hlebushki.lab.sel/O=Хлебушек"

# --- SAN: DNS-имя + публичный IP ноды (на случай обращения прямо по IP) ---
# ВАЖНО: DNS-имена в subjectAltName — только ASCII (RFC 5280, dNSName это
# IA5String). Кириллическое доменное имя — только в Punycode:
# xn--90ahbub4ck2a.xn--80ac2a.xn--e1amq. Наш домен латинский, поэтому здесь
# вопрос не острый, но openssl такое имя принял бы молча, а браузер не
# распознал бы.
cat > /tmp/san.cnf <<'EOF'
subjectAltName=DNS:hlebushki.lab.sel,IP:<публичный-IP-ноды>
extendedKeyUsage=serverAuth
EOF

sudo openssl x509 -req -in hlebushki.lab.sel.csr \
  -CA tlsca.crt -CAkey tlsca.key -CAcreateserial \
  -out hlebushki.lab.sel.crt -days 825 -sha256 -extfile /tmp/san.cnf

# --- цепочка для nginx: сертификат сервера + корень ---
cat hlebushki.lab.sel.crt tlsca.crt > hlebushki.lab.sel.fullchain.crt

sudo chmod 600 tlsca.key hlebushki.lab.sel.key

# --- проверить, что имя читается по-русски ---
openssl x509 -in tlsca.crt -noout -subject
# ожидаем:  subject=CN=Хлебушек Lab TLS CA, O=lab.sel
# без -utf8 было бы: subject=CN=Ð¥Ð»ÐµÐ±ÑƒÑˆÐµÐº Lab TLS CA, O=lab.sel
```

> **Проверено экспериментально** на openssl 4.1.0: с `-utf8` — `subject=CN=Хлебушек
> Lab TLS CA`; без `-utf8` — `subject=CN=Ð¥Ð»ÐµÐ±ÑƒÑˆÐµÐº Lab TLS CA`. С конфигом
> `utf8 = yes` + `string_mask = utf8only` результат тот же, что и с `-utf8`.


# --- SAN: DNS-имя + публичный IP ноды (на случай обращения прямо по IP) ---
cat > /tmp/san.cnf <<'EOF'
subjectAltName=DNS:hlebushki.lab.sel,IP:<публичный-IP-ноды>
extendedKeyUsage=serverAuth
EOF

sudo openssl x509 -req -in hlebushki.lab.sel.csr \
  -CA tlsca.crt -CAkey tlsca.key -CAcreateserial \
  -out hlebushki.lab.sel.crt -days 825 -sha256 -extfile /tmp/san.cnf

# --- цепочка для nginx: сертификат сервера + корень ---
cat hlebushki.lab.sel.crt tlsca.crt > hlebushki.lab.sel.fullchain.crt

sudo chmod 600 tlsca.key hlebushki.lab.sel.key
```

> **Альтернатива попроще:** самоподписанный сертификат
> (`openssl req -x509 -newkey rsa:2048 -nodes -keyout ... -out ...`) и доверие к
> нему на Mac. Работает, но не показывает «свою инфраструктуру CA» — а это
> ровно то, чему Фаза 0.1 учила. Поэтому делаем полноценный CA.
>
> **Ключи и сертификаты в репозиторий не попадают** — только на ноду и на Mac.

#### Шаг 2. Доверие на Mac

Корневой CA надо добавить в системный Keychain, иначе браузер и `curl`
предупредят о самоподписанном сертификате:

```sh
# на Mac: забрать корневой CA с ноды CA-ноды
# (через алиас `fbsd-ca-sel` из ~/.ssh/config — короче и без IP)
scp -J fbsd-3-sel fbsd-ca-sel:/usr/local/tlsca/tlsca.crt ~/

# добавить как доверенный корень
sudo security add-trusted-cert -d -r trustRoot \
  -k /Library/Keychains/System.keychain ~/tlsca.crt

# проверить, что ключ в системном Keychain
security find-certificate -a -c "Хлебушек Lab TLS CA" \
  /Library/Keychains/System.keychain
```

#### Шаг 3. Имя → адрес

```sh
# на Mac
echo "<публичный-IP-ноды> hlebushki.lab.sel" | sudo tee -a /etc/hosts
dscacheutil -q host -a name hlebushki.lab.sel
```

Записываем **публичный** адрес: снаружи Metabase должна открываться по имени,
и DNS-записи у нашего учебного домена нет — значит, резолвим через `/etc/hosts`
на самом клиенте.

Приватный адрес тоже сработал бы — правило `rdr on vtnet0 proto tcp to port
443` срабатывает на **любой** входящий на 443, и приватный адрес ноды тоже на
`vtnet0`. Но для внешнего клиента нужен публичный.

> **Публичный IP ноды в репозитории не указывается.** В командах — плейсхолдер
> `<публичный-IP-ноды>`, в конфигурационных файлах (nginx.conf, Bastillefile,
> pf.conf) публичного адреса нет вообще: там только внутренние `10.10.10.x`.
> В `docs/architecture.md` публичные адреса замазаны как `178.72.xxx.xxx`.

#### Шаг 4. Положить сертификат и ключ в jail `web`

```sh
# на ноде fbsd-3-sel — ноды в одной сети Selectel, поэтому приватный адрес
# CA-ноды работает; SSH-алиас `fbsd-ca-sel` на самой ноде не настроен
sudo scp <user>@<CA-нода>:/usr/local/tlsca/hlebushki.lab.sel.fullchain.crt /tmp/
sudo scp <user>@<CA-нода>:/usr/local/tlsca/hlebushki.lab.sel.key /tmp/

sudo bastille cp web /tmp/hlebushki.lab.sel.fullchain.crt /usr/local/etc/nginx/ssl/
sudo bastille cp web /tmp/hlebushki.lab.sel.key /usr/local/etc/nginx/ssl/

sudo bastille cmd web chmod 600 /usr/local/etc/nginx/ssl/hlebushki.lab.sel.key
sudo bastille cmd web ls -l /usr/local/etc/nginx/ssl/
```

`bastille cp` — `bastille cp TARGET HOST_PATH JAIL_PATH`; ключ копируется
**с хоста** в jail.

**В шаблоне** то же самое делается строками `CP` — но тогда файлы должны лежать
**в каталоге шаблона** (в репозитории их быть не должно, это приватные ключи):

```
CP hlebushki.lab.sel.fullchain.crt /usr/local/etc/nginx/ssl/
CP hlebushki.lab.sel.key /usr/local/etc/nginx/ssl/
```

#### Шаг 5. Конфигурация nginx в jail `web`

Сначала посмотреть, что там стоит по умолчанию:

```sh
sudo bastille cmd web cat /usr/local/etc/nginx/nginx.conf
```

Свой конфиг — образец лежит в репозитории:
[`templates/web/nginx.conf`](./templates/web/nginx.conf). На ноду его нужно
положить либо в каталог шаблона (тогда в `web/Bastillefile` нужна строка
`CP nginx.conf /usr/local/etc/nginx/nginx.conf`), либо скопировать вручную:
`bastille cp web /tmp/nginx.conf /usr/local/etc/nginx/nginx.conf`.

```nginx
worker_processes  1;
error_log  /var/log/nginx/error.log info;
pid        /var/run/nginx.pid;

events {
    worker_connections  256;
}

http {
    include       /usr/local/etc/nginx/mime.types;
    default_type  application/octet-stream;
    access_log    /var/log/nginx/access.log;
    sendfile      on;
    keepalive_timeout  65;

    server {
        listen 443 ssl;
        server_name hlebushki.lab.sel;

        ssl_certificate     /usr/local/etc/nginx/ssl/hlebushki.lab.sel.fullchain.crt;
        ssl_certificate_key /usr/local/etc/nginx/ssl/hlebushki.lab.sel.key;
        ssl_protocols       TLSv1.2 TLSv1.3;

        location / {
            proxy_pass http://10.10.10.21:3000;

            # Metabase сам генерирует абсолютные ссылки и редиректы —
            # без этих заголовков она будет отдавать редирект на :3000.
            proxy_set_header Host              $host;
            proxy_set_header X-Real-IP         $remote_addr;
            proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto https;
            proxy_set_header X-Forwarded-Host  $host;

            # Metabase использует WebSocket для live-обновлений дашбордов
            proxy_http_version 1.1;
            proxy_set_header Upgrade    $http_upgrade;
            proxy_set_header Connection "upgrade";
            proxy_read_timeout 300s;
        }
    }
}
```

Применить:

```sh
sudo bastille cmd web service nginx reload      # или restart, если reload не сработал
sudo bastille cmd web service nginx status
```

#### Шаг 6. PF: проброс 443

В `docs/phase-2/pf-ruleset-jails.conf` — рядом с существующим `rdr` на 80:

```pf
# Проброс 443/tcp в jail `web` — там nginx с сертификатом.
rdr on $ext_if proto tcp to port 443 -> 10.10.10.10 port 443
```

и в фильтрующей секции — рядом с разрешением для 80:

```pf
# Проброс HTTPS в jail: после rdr-трансляции dst = 10.10.10.10:443
pass in on $ext_if proto tcp from any to 10.10.10.10 port 443 keep state
```

Применять — **с автооткатом по таймеру**, как в Шаге 3 Дня 3:

```sh
sudo cp /etc/pf.conf /etc/pf.conf.bak-$(date +%Y%m%d-%H%M)
BAK=/etc/pf.conf.bak-$(date +%Y%m%d-%H%M)
sudo sh -c "(sleep 180; pfctl -f $BAK) >/dev/null 2>&1 &"
sudo pfctl -nf /etc/pf.conf && sudo pfctl -f /etc/pf.conf
# новая SSH-сессия для проверки, затем:
sudo pkill -f "sleep 180; pfctl -f $BAK"
```

#### Шаг 7. Проверки

```sh
# 1. TLS и цепочка
openssl s_client -connect hlebushki.lab.sel:443 -servername hlebushki.lab.sel </dev/null

# 2. сам сервис — должен ответить Metabase
curl -sS -o /dev/null -w '%{http_code} %{ssl_verify_result}\n' https://hlebushki.lab.sel/

# 3. редиректы Metabase не должны вести на :3000
curl -sSI https://hlebushki.lab.sel/ | grep -i location

# 4. в логах nginx — реальный IP клиента, а не IP прокси
sudo bastille cmd web tail -n 20 /var/log/nginx/access.log

# 5. порт 3000 снаружи закрыт
nmap -Pn -p 3000 <публичный-IP-ноды>

# 6. PF видит соединение
sudo pfctl -ss | grep 443
```

Ожидание: `http_code 200`, `ssl_verify_result 0` (проверка успешна — корень CA
в Keychain), в access.log — адрес клиента, `nmap` по 3000 — `filtered`.

#### Шаг 8. Откат

```sh
# убрать rdr 443 и pass для 443 из /etc/pf.conf, затем
sudo pfctl -nf /etc/pf.conf && sudo pfctl -f /etc/pf.conf
# nginx вернуть на :80 или остановить
sudo bastille cmd web service nginx stop
```

#### Нюансы, о которых надо знать заранее

| Нюанс | Что сделать |
|---|---|
| Metabase отдаёт **абсолютные ссылки** и редиректы | Проксировать `X-Forwarded-Proto` и `X-Forwarded-Host` — иначе редирект уведёт на `10.10.10.21:3000` |
| Metabase держит **WebSocket** для live-обновлений | `proxy_http_version 1.1` + заголовки `Upgrade`/`Connection` |
| `listen 443 ssl` требует **сертификат и ключ** с правами | Ключ — `chmod 600`, владелец `root` (nginx master работает от root, воркеры — от `www`) |
| **Время на ноде** должно быть верным, иначе TLS ругается | `ntpd` на ноде уже включён (День 0) |
| **Порт 3000** остаётся доступен **внутри** jail-сети | Это нормально: он в подсети `10.10.10.0/24`; снаружи закрыт, потому что `rdr` для него не заведён |
| `memoryuse 4G` у jail `web` в шаблоне — 512 МБ | Для nginx с TLS хватит; но в шаблоне web сейчас `LIMITS add memoryuse 512M` — при необходимости поднять |


## 2. Структура данных

Схема построена как **звезда**: справочники (dimensions) вокруг трёх таблиц фактов
(facts). Измерения отвечают на вопрос «что», факты — «сколько и когда».

### 2.1. Меню

Меню взято с публичного меню сети пекарен (2ГИС / Zoon, ноябрь 2026): реальная
структура категорий и реальные ценовые уровни. В «Хлебушек» перенесена
**структура и ценовой уровень**, бренд — свой.

| Категория | Позиций | Примеры и цены (₽) |
|---|---|---|
| **Хлеб** | 7 | Фокачча 121, Бородинский 128, Ржаной 122, Пульезе 144, Хоккайдо 164, Тартин 192, Кантри 222 |
| **Слойка** | 10 | Фисташковая косичка 126, Курник 168, Кленовый пекан 181, Розан с творогом и персиком 193 |
| **Пирожки** | 2 | Пирожок с капустой 78, Пирожок с яблоком 78 |
| **Сэндвичи** | 8 | Круассан классический 94, Сосиска с сыром в слоеном тесте 149, Круассан с ветчиной 205, Мини пицца, Фокачча с курицей 250, Круассан с цыплёнком 309, Круассан с красной рыбой 319 |
| **Пирожные** | 4 | Булочка заварная со сливками 106, Кейк-Попс 114, Молочный ломтик 220, Сникерс 220 |
| **Макароны** | 2 | Макарон фисташковый 79, Макарон шоколадный |
| **Кофе** | 6 | Эспрессо 119, Американо 139–169, Капучино 179, Латте 219, Бурундучино 219, Раф 229 |
| **Холодные напитки** | 6 | Айс американо 189, Айс латте 209, Матча 179, Пчёлка 239, Эспрессо-тоник, Айс матча |
| **Торты** | 4 | Наполеон 656, Сметанник 1096, Морковный 1128, Красный Бархат 1424 |
| **Пироги** | 4 | С лимоном 592, С беконом и картофелем 792, С вишней и клюквой 1304, С лососем 2464 |

Итого **~53 позиции**. Цены фиксированы по меню (без скидок), средний чек
сложится в диапазоне 350–700 ₽ — как в реальной сети.

### 2.2. Справочники: ключи и связи

#### Принципы

1. **Суррогатный ключ + бизнес-ключ.** У каждой сущности есть целочисленный
   `id` (PK) и человекочитаемый `code`/`sku` с `UNIQUE`. Связи в фактах идут по
   `id` — они не меняются при переименовании точки или товара, тогда как `code`
   может. В отчётах `code` понятнее, поэтому в витринах он и выводится.
2. **Справочник не удаляют — его деактивируют.** Отсюда `is_active` у кассиров и
   у точек: исторические чеки должны оставаться валидными. Поэтому FK объявлены
   с `ON DELETE RESTRICT`, а удаление точки в словаре означает «больше не
   открыта», но не «стереть из базы».
3. **Календарь — справочник, а не вычисление в запросах.** `dim_date` хранит
   готовые `year`, `quarter`, `month`, `week`, `dow`, признаки выходного и
   праздника. Сравнения год-к-году и рейтинги по «дню недели» без неё
   превратились бы в вычисления по дате прямо в запросе Metabase — медленно и
   непроверяемо.
4. **Время — отдельный справочник суток.** `dim_time` с PK `hour` (0–23) и
   признаком части суток (`утро`/`обед`/`вечер`/`ночь`) — по нему считается
   «популярный продукт по часам».
5. **Иерархия категорий — самоссылка.** `dim_category.parent_id` → сама на
   себя: «Хлеб» → «Ржаной хлеб» → «Бородинский». Уровень вложенности в витринах
   не раскрывается (это отдельная задача), но структура в модели есть.

#### Справочники

| Таблица | PK | FK | UNIQUE | Комментарий |
|---|---|---|---|---|
| `dim_cluster` | `id serial` | — | `code` | **куст** — группа из 3–4 точек в одном районе/ТЦ |
| `dim_store` | `id serial` | `cluster_id → dim_cluster(id)` | `code` | 10 точек: 4 + 3 + 3 по кустам |
| `dim_position` | `id serial` | — | `code` | **справочник ролей**: trainee (стажёр), cashier (кассир-бариста), senior (старший смены) |
| `dim_cashier` | `id serial` | `store_id → dim_store(id)`, `position_id → dim_position(id)` | `code` | вымышленные сотрудники: привязка к должности, дата найма, статус активности |
| `dim_category` | `id serial` | `parent_id → dim_category(id)` | `code` | 10 категорий из меню |
| `dim_product` | `id serial` | `category_id → dim_category(id)` | `sku` | ~53 SKU с ценами из меню |
| `dim_date` | `date date` | — | — | календарь: `year`, `quarter`, `month`, `week` (ISO), `dow` (ISO 1–7), `is_weekend`, `is_holiday` |
| `dim_time` | `hour smallint` | — | — | 0–23 и `part_of_day` |

```sql
CREATE TABLE dim_position (
    id               serial PRIMARY KEY,
    code             text NOT NULL UNIQUE,      -- trainee / cashier / senior
    name             text NOT NULL,             -- Стажёр / Кассир-бариста / Старший смены
    grade_level      smallint NOT NULL DEFAULT 1,
    base_hourly_rate numeric(10,2)              -- ставка за час, ₽
);

CREATE TABLE dim_cashier (
    id          serial PRIMARY KEY,
    code        text NOT NULL UNIQUE,
    name        text NOT NULL,
    store_id    int  NOT NULL REFERENCES dim_store(id),
    position_id int  NOT NULL REFERENCES dim_position(id),
    hired_date  date,
    is_active   boolean NOT NULL DEFAULT true
);
```

`hired_date` — чтобы видеть новичков: у человека, работающего третий месяц,
выручка за смену не сравнима с опытным сотрудником. `base_hourly_rate` у
должности — точка опоры для отчёта «выручка на час ставки», если понадобится.

#### ER-диаграмма

```mermaid
erDiagram
    dim_cluster {
        int  id PK
        text code UK
        text name
        text city
    }
    dim_store {
        int  id PK
        text code UK
        text name
        int  cluster_id FK
        text city
        text address
        date opened_date
        text format
        bool is_active
    }
    dim_position {
        int     id PK
        text    code UK
        text    name
        smallint grade_level
        numeric base_hourly_rate
    }
    dim_cashier {
        int  id PK
        text code UK
        text name
        int  store_id FK
        int  position_id FK
        date hired_date
        bool is_active
    }
    dim_category {
        int  id PK
        text code UK
        text name
        int  parent_id FK
    }
    dim_product {
        int     id PK
        text    sku UK
        text    name
        int     category_id FK
        text    unit
        numeric list_price
    }
    dim_date {
        date date PK
        int  year
        int  quarter
        int  month
        int  week
        int  dow
        bool is_weekend
        bool is_holiday
    }
    dim_time {
        smallint hour PK
        text     part_of_day
    }
    fact_sale {
        int      id PK
        text     sale_no UK
        timestamp ts
        date     date_id FK
        smallint hour FK
        int      store_id FK
        int      cashier_id FK
        text     order_type
        int      items_count
        numeric  total_amount
        text     status
        int      refunded_sale_id FK
    }
    fact_sale_item {
        int     id PK
        int     sale_id FK
        int     line_no
        int     product_id FK
        numeric qty
        numeric unit_price
        numeric amount
    }
    fact_payment {
        int     id PK
        int     sale_id FK
        text    method
        numeric amount
    }

    dim_cluster  ||--o{ dim_store   : "куст объединяет точки"
    dim_store    ||--o{ dim_cashier : "сотрудники точки"
    dim_position ||--o{ dim_cashier : "должность"
    dim_category ||--o{ dim_category : "иерархия категорий"
    dim_category ||--o{ dim_product  : "товар в категории"
    dim_store    ||--o{ fact_sale    : "продажи в точке"
    dim_cashier  ||--o{ fact_sale    : "кассир обслужил чек"
    dim_date     ||--o{ fact_sale    : "дата чека"
    dim_time     ||--o{ fact_sale    : "час чека"
    fact_sale    ||--o{ fact_sale_item : "позиции чека"
    dim_product  ||--o{ fact_sale_item : "товар в позиции"
    fact_sale    ||--o{ fact_payment   : "оплаты чека"
```

#### Факты: ключи

| Таблица | PK | FK | UNIQUE | Комментарий |
|---|---|---|---|---|
| `fact_sale` | `id serial` | `store_id`, `cashier_id`, `date_id`, `hour`, `refunded_sale_id` (self) | `sale_no` | `ts` — точное время; `date_id`/`hour` — для joins со справочниками |
| `fact_sale_item` | `id serial` | `sale_id`, `product_id` | `(sale_id, line_no)` | `line_no` — номер позиции в чеке, один товар может идти двумя строками |
| `fact_payment` | `id serial` | `sale_id` | — | один чек может оплачен несколькими способами |

> **Почему `date_id` и `hour` хранятся рядом с `ts`.** Чтобы FK работали и чтобы
> витрины не пересчитали календарь: `ts::date` — выражение, на которое FK не
> повесить. Дублирование `ts` дёшево, а `date_id`/`hour` дают честные ссылки и
> ускоряют группировки.

#### Ссылочная целостность и индексы

```sql
-- справочники не удаляем, а деактивируем
ALTER TABLE dim_store   ADD CONSTRAINT fk_store_cluster   FOREIGN KEY (cluster_id)  REFERENCES dim_cluster(id)  ON DELETE RESTRICT;
ALTER TABLE dim_cashier ADD CONSTRAINT fk_cashier_store    FOREIGN KEY (store_id)    REFERENCES dim_store(id)    ON DELETE RESTRICT;
ALTER TABLE dim_cashier ADD CONSTRAINT fk_cashier_position FOREIGN KEY (position_id) REFERENCES dim_position(id) ON DELETE RESTRICT;

-- индексы под фильтры отчётов
CREATE INDEX idx_sale_date       ON fact_sale (date_id);
CREATE INDEX idx_sale_store_date ON fact_sale (store_id, date_id);
CREATE INDEX idx_sale_cashier    ON fact_sale (cashier_id, date_id);
CREATE INDEX idx_item_sale       ON fact_sale_item (sale_id);
CREATE INDEX idx_item_product    ON fact_sale_item (product_id);
CREATE INDEX idx_pay_sale        ON fact_payment (sale_id);
```

### 2.3. Факты

| Таблица | Ключевые поля |
|---|---|
| `fact_sale` | id, sale_no, ts, date_id, hour, store_id, cashier_id, order_type, items_count, total_amount, status, refunded_sale_id |
| `fact_sale_item` | id, sale_id, line_no, product_id, qty, unit_price, amount |
| `fact_payment` | id, sale_id, method, amount |

`status`: `closed` / `refunded`; `order_type`: `takeaway` / `dine_in`;
`method`: `cash` / `card` / `sbp`; `refunded_sale_id` — ссылка на исходный чек при
возврате (возврат оформляем **отдельным чеком** со ссылкой, а не изменением
исходного — так сохраняется и сумма продажи, и факт возврата).

**Скидок и бонусов в модели нет** — значит, и нет колонок под них: ни
`discount_amount`, ни способа оплаты `loyalty`. Всё, что не моделируем, не
заводим в схему, иначе отчёты будут считать пустоту и создавать ложное
впечатление работающей аналитики. Вернёмся к этому отдельной задачей.

### 2.4. Витрины

Витрины — это **материализованные** представления: считаются один раз при
сборке, а Metabase читает их как обычные таблицы. Сборка всех витрин —
идемпотентный скрипт `scripts/build-views.sh` (День 6).

Порядок сборки важен: сначала «сырые» агрегаты, потом витрины, которые считаются
поверх них.

#### `mv_sales_daily` — продажи по дням

```sql
CREATE MATERIALIZED VIEW mv_sales_daily AS
SELECT s.date_id::date          AS d,
       st.id                    AS store_id,      -- ← было st.store_id: в dim_store
       st.cluster_id,                               --   колонки store_id нет
       count(DISTINCT s.id)    AS checks,
       sum(s.total_amount)     AS revenue,
       sum(s.items_count)      AS items
FROM fact_sale s
JOIN dim_store st ON st.id = s.store_id
WHERE s.status = 'closed'
GROUP BY 1, 2, 3;
```

> **Опечатка, найденная при ревизии:** в первой версии было `st.store_id` —
> такого столбца в `dim_store` нет (там `id`), и запрос падал бы с ошибкой
> «column does not exist». Правильно — `st.id AS store_id`.

#### `mv_sales_period` — периоды и сравнение год-к-году

Одна витрина на три гранулярности (`dow` — день недели внутри года, `week` —
календарная неделя, `month` — календарный месяц). Ключ периода — пара
`(period_type, year, period_num)`, где `period_num` = `dow` / `week` / `month`
соответственно.

Главное — **колонки год-к-году считаются прямо в витрине** (self-join по сдвигу
года), поэтому в Metabase не нужно писать ни одного подзапроса:

```sql
CREATE MATERIALIZED VIEW mv_sales_period AS
WITH per_store AS (
    -- день недели внутри года
    SELECT 'dow'::text AS period_type, dt.year::int AS year,
           dt.dow::int AS period_num, dt.dow::int AS dow,
           st.cluster_id, st.id AS store_id,
           count(*) AS checks, sum(s.total_amount) AS revenue,
           sum(s.items_count) AS items
    FROM fact_sale s
    JOIN dim_store st ON st.id = s.store_id
    JOIN dim_date dt ON dt.date = s.date_id
    WHERE s.status = 'closed'
    GROUP BY 2, 3, 4, 5, 6, 7

    UNION ALL

    -- календарная неделя
    SELECT 'week', dt.year::int, dt.week::int, NULL::int,
           st.cluster_id, st.id,
           count(*), sum(s.total_amount), sum(s.items_count)
    FROM fact_sale s
    JOIN dim_store st ON st.id = s.store_id
    JOIN dim_date dt ON dt.date = s.date_id
    WHERE s.status = 'closed'
    GROUP BY 2, 3, 4, 5, 6

    UNION ALL

    -- календарный месяц
    SELECT 'month', dt.year::int, dt.month::int, NULL::int,
           st.cluster_id, st.id,
           count(*), sum(s.total_amount), sum(s.items_count)
    FROM fact_sale s
    JOIN dim_store st ON st.id = s.store_id
    JOIN dim_date dt ON dt.date = s.date_id
    WHERE s.status = 'closed'
    GROUP BY 2, 3, 4, 5, 6
)
SELECT
    c.*,
    p.revenue                       AS revenue_prev,
    p.checks                        AS checks_prev,
    round(c.revenue - p.revenue, 2)  AS revenue_delta,
    round((c.revenue - p.revenue) * 100.0 / NULLIF(p.revenue, 0), 1) AS revenue_delta_pct,
    round((c.checks - p.checks) * 100.0 / NULLIF(p.checks, 0), 1)   AS checks_delta_pct
FROM per_store c
LEFT JOIN per_store p
       ON  p.period_type = c.period_type
       AND p.year        = c.year - 1
       AND p.period_num  = c.period_num
       AND p.store_id    = c.store_id;
```

**Почему дельту можно свободно суммировать.** `delta = current − previous`, то
есть величина линейна по аддитиву: сумма дельт по кусту равна дельте суммы по
кусту. Поэтому в Metabase можно фильтровать по кусту и суммировать готовые
`revenue_delta` — пересчитывать ничего не нужно.

#### Представления под четыре сравнения

Тонкие представления поверх витрин — чтобы в Metabase выбирать понятное
название, а не «period_type = 'dow' AND ...».

```sql
-- 1. Календарный день к календарному дню прошлого года
CREATE VIEW v_yoy_day AS
SELECT c.d AS d,
       c.store_id, c.cluster_id,
       c.checks, c.revenue, c.items,
       p.checks AS checks_prev, p.revenue AS revenue_prev,
       round(c.revenue - p.revenue, 2) AS revenue_delta,
       round((c.revenue - p.revenue) * 100.0 / NULLIF(p.revenue, 0), 1) AS revenue_delta_pct
FROM mv_sales_daily c
LEFT JOIN mv_sales_daily p
       ON p.d = (c.d - interval '1 year')::date
      AND p.store_id = c.store_id;

-- 2. День недели к дню недели прошлого года
CREATE VIEW v_yoy_dow AS
SELECT c.year, c.dow, c.store_id, c.cluster_id,
       c.checks, c.revenue, c.items,
       p.checks AS checks_prev, p.revenue AS revenue_prev,
       round((c.revenue - p.revenue) * 100.0 / NULLIF(p.revenue, 0), 1) AS revenue_delta_pct
FROM mv_sales_period c
LEFT JOIN mv_sales_period p
       ON p.period_type = 'dow' AND p.year = c.year - 1
      AND p.dow = c.dow AND p.store_id = c.store_id
WHERE c.period_type = 'dow';

-- 3. Неделя к неделе прошлого года
CREATE VIEW v_yoy_week AS
SELECT c.year, c.period_num AS week, c.store_id, c.cluster_id,
       c.checks, c.revenue, c.items,
       p.checks AS checks_prev, p.revenue AS revenue_prev,
       round((c.revenue - p.revenue) * 100.0 / NULLIF(p.revenue, 0), 1) AS revenue_delta_pct
FROM mv_sales_period c
LEFT JOIN mv_sales_period p
       ON p.period_type = 'week' AND p.year = c.year - 1
      AND p.period_num = c.period_num AND p.store_id = c.store_id
WHERE c.period_type = 'week';

-- 4. Месяц к месяцу прошлого года
CREATE VIEW v_yoy_month AS
SELECT c.year, c.period_num AS month, c.store_id, c.cluster_id,
       c.checks, c.revenue, c.items,
       p.checks AS checks_prev, p.revenue AS revenue_prev,
       round((c.revenue - p.revenue) * 100.0 / NULLIF(p.revenue, 0), 1) AS revenue_delta_pct
FROM mv_sales_period c
LEFT JOIN mv_sales_period p
       ON p.period_type = 'month' AND p.year = c.year - 1
      AND p.period_num = c.period_num AND p.store_id = c.store_id
WHERE c.period_type = 'month';
```

> **Нюанс календарной недели.** Неделя определяется ISO-неделей (`dim_date.week`),
> а год в витрине — календарный. На границе года (неделя, попавшая на два года)
> сравнение уедет на неделю; для учебных данных (март–май) это не проявляется,
> но для полного года придётся считать `year` как ISO-год, а не календарный.

#### `mv_product_popularity` — популярный продукт по часам и дням недели

```sql
CREATE MATERIALIZED VIEW mv_product_popularity AS
WITH per_product_hour AS (
    SELECT s.date_id::date AS d,
           dt.dow::int      AS dow,
           s.hour::int      AS hour,
           st.cluster_id,
           st.id            AS store_id,
           si.product_id,
           sum(si.qty)          AS qty,
           sum(si.amount)       AS revenue,
           count(DISTINCT s.id) AS checks
    FROM fact_sale_item si
    JOIN fact_sale s ON s.id = si.sale_id
    JOIN dim_store st ON st.id = s.store_id
    JOIN dim_date dt ON dt.date = s.date_id
    WHERE s.status = 'closed'
    GROUP BY 1, 2, 3, 4, 5, 6
)
SELECT p.*,
       sum(p.revenue) OVER (PARTITION BY p.dow, p.hour) AS slot_revenue,
       round(p.revenue * 100.0
             / NULLIF(sum(p.revenue) OVER (PARTITION BY p.dow, p.hour), 0), 1) AS slot_share_pct,
       dense_rank() OVER (PARTITION BY p.dow, p.hour ORDER BY p.revenue DESC) AS rank_in_slot,
       dense_rank() OVER (PARTITION BY p.hour ORDER BY p.revenue DESC)        AS rank_in_hour
FROM per_product_hour p;
```

Отвечает на вопрос «что и когда любят»: в понедельник в 8 утра лидирует круассан
классический, в субботу в 18 — торт «Наполеон». `rank_in_slot` — место товара в
своём слоте (день недели × час), `slot_share_pct` — его доля в выручке слота.

#### `mv_basket` — наполненность чека

```sql
CREATE MATERIALIZED VIEW mv_basket AS
SELECT s.date_id::date      AS d,
       st.cluster_id,
       st.id                AS store_id,
       count(*)             AS checks,
       avg(s.items_count)   AS avg_items,        -- позиций в чеке
       avg(s.total_amount)  AS avg_check,        -- средний чек
       avg(s.total_amount / s.items_count) AS avg_item_price,
       count(*) FILTER (WHERE s.items_count = 1)  AS one_item_checks,
       count(*) FILTER (WHERE s.items_count >= 4) AS fat_checks
FROM fact_sale s
JOIN dim_store st ON st.id = s.store_id
WHERE s.status = 'closed'
GROUP BY 1, 2, 3;
```

#### `mv_basket_mix` — состав чека по категориям

```sql
CREATE MATERIALIZED VIEW mv_basket_mix AS
SELECT si.sale_id,
       c.parent_id AS category_id,
       sum(si.amount) AS amount
FROM fact_sale_item si
JOIN dim_product p ON p.id = si.product_id
JOIN dim_category c ON c.id = p.category_id
GROUP BY 1, 2;
```

#### `mv_cashier_rating` — рейтинг кассиров

Витрина объединяет продажи кассиров по дням, а оконными функциями сразу считает
выручку и средний чек за день, неделю и месяц (без схлопывания строк), место
кассира в рейтинге внутри своего куста и по всей сети, и долю выручки кассира в
выручке его пекарни за день.

```sql
CREATE MATERIALIZED VIEW mv_cashier_rating AS
WITH daily_cashier AS (
    -- 1. Базовая агрегация продаж кассира за каждый рабочий день
    SELECT
        s.date_id::date          AS d,
        dt.week,
        dt.month,
        dt.year,
        st.cluster_id,
        s.store_id,
        s.cashier_id,
        count(DISTINCT s.id)     AS checks_day,
        sum(s.total_amount)      AS rev_day,
        round(avg(s.total_amount), 2) AS avg_check_day,
        round(avg(s.items_count), 2)  AS avg_items_day
    FROM fact_sale s
    JOIN dim_store st ON st.id = s.store_id
    JOIN dim_date dt ON dt.date = s.date_id
    WHERE s.status = 'closed'
    GROUP BY 1, 2, 3, 4, 5, 6, 7
),
period_totals AS (
    -- 2. Показатели кассира за неделю и месяц — оконными функциями
    SELECT
        dc.*,
        sum(dc.rev_day) OVER (PARTITION BY dc.cashier_id, dc.year, dc.week)  AS rev_week,
        sum(dc.rev_day) OVER (PARTITION BY dc.cashier_id, dc.year, dc.month) AS rev_month,
        count(dc.d) OVER (PARTITION BY dc.cashier_id, dc.year, dc.week)      AS shifts_week,
        count(dc.d) OVER (PARTITION BY dc.cashier_id, dc.year, dc.month)     AS shifts_month,
        sum(dc.rev_day) OVER (PARTITION BY dc.store_id, dc.d)                 AS store_rev_day
    FROM daily_cashier dc
)
SELECT
    pt.d, pt.year, pt.week, pt.month,
    pt.cluster_id, pt.store_id, pt.cashier_id,
    c.name              AS cashier_name,
    pos.name            AS position_name,
    pos.grade_level     AS grade_level,

    -- метрики за день
    pt.checks_day,
    pt.rev_day,
    pt.avg_check_day,
    pt.avg_items_day,
    round(pt.rev_day * 100.0 / NULLIF(pt.store_rev_day, 0), 1) AS store_share_pct,

    -- метрики за неделю и месяц, включая выручку за смену
    pt.rev_week,
    pt.shifts_week,
    round(pt.rev_week / NULLIF(pt.shifts_week, 0), 2)  AS rev_per_shift_week,
    pt.rev_month,
    pt.shifts_month,
    round(pt.rev_month / NULLIF(pt.shifts_month, 0), 2) AS rev_per_shift_month,

    -- оконные рейтинги (1-е место = максимальная выручка)
    dense_rank() OVER (PARTITION BY pt.d ORDER BY pt.rev_day DESC) AS rank_network_day,
    dense_rank() OVER (PARTITION BY pt.d, pt.cluster_id ORDER BY pt.rev_day DESC) AS rank_cluster_day,
    dense_rank() OVER (PARTITION BY pt.year, pt.week
                        ORDER BY (pt.rev_week / NULLIF(pt.shifts_week, 0)) DESC) AS rank_network_week,
    dense_rank() OVER (PARTITION BY pt.year, pt.month
                        ORDER BY (pt.rev_month / NULLIF(pt.shifts_month, 0)) DESC) AS rank_network_month,
    round((percent_rank() OVER (PARTITION BY pt.year, pt.month ORDER BY pt.rev_month))::numeric, 2)
        AS percentile_month
FROM period_totals pt
JOIN dim_cashier c ON c.id = pt.cashier_id
LEFT JOIN dim_position pos ON pos.id = c.position_id;
```

**Почему это ложится на дашборды Metabase:**

- **Честное сравнение смен.** Кассиры работают по разным графикам (кто-то 2/2,
  кто-то подменяет коллег). Оконная `count(dc.d) OVER (...)` сама считает число
  рабочих дней кассира в неделе и месяце, поэтому рейтинг строится по средней
  выручке за смену (`rev_per_shift_month`), а не по валу.
- **Два уровня сравнения.** `rank_network_*` — топ продажников всей сети,
  `rank_cluster_*` — лидер внутри конкретного куста (ТЦ или спальный район).
- **Вклад в смену.** `store_share_pct` показывает, какую долю выручки точки
  закрыл конкретный сотрудник.
- **Простые запросы из Metabase.** Никаких подзапросов: выбираем фильтр
  `d = вчера` (или `month = текущий месяц`) и сортируем по `rank_network_day`
  либо `rank_network_month`.

**Оговорка по `shifts_*`.** Считаются дни, в которые у кассира **были продажи**,
а не все смены по графику. Для кассира с недельным отпуском это занижает
`rev_per_shift`. Точный «сменный» KPI требует отдельного справочника расписания —
это осознанно оставлено за рамками текущей модели.

#### Порядок сборки и пересборки

| Шаг | Объект | Зависит от |
|---|---|---|
| 1 | `dim_date`, `dim_time` | — (заполняются генератором) |
| 2 | `mv_sales_daily`, `mv_sales_period`, `mv_basket`, `mv_basket_mix`, `mv_product_popularity`, `mv_cashier_rating` | факты + справочники |
| 3 | `v_yoy_day`, `v_yoy_dow`, `v_yoy_week`, `v_yoy_month` | витрины из шага 2 |

Витрины **не обновляются автоматически**: пересборка — явное действие
(`REFRESH MATERIALIZED VIEW` или пересборка скриптом), иначе отчёт может
показать данные разной свежести.

## 3. Генерация данных

### 3.1. Объём

Фактический прогон генератора (seed 20260301, полный объём):

| Что | Сколько |
|---|---|
| Периоды | март–май 2026 и март–май 2025 (184 дня, сравнение год-к-году) |
| Точки | 10 (3 куста: 4 + 3 + 3); в 2025-м работали 9 — `ST-10` открылась в сентябре 2025 |
| Чеков | **643 577** (включая возвраты), в среднем ~380 на точку в день |
| Строк позиций | **1 863 149** (в среднем 2,89 позиции на чек) |
| Платежей | **726 329** (в среднем 1,13 способа на чек) |
| Сотрудников | 40 (по 4 на точку) + 3 должности |
| CSV на диске | **131 МБ** |
| Время генерации | ~6 секунд на ноутбуке |

Оценка была ~730 тыс. чеков и 150–200 МБ — фактически меньше, потому что две
точки в 2025-м ещё не работали, а недельные и месячные коэффициенты режут
средний чек за день.

### 3.2. Модель спроса

Базовый чек/день на точку раскладывается по:

- **дню недели**: будни ~0,85 от среднего, пятница ~1,15, суббота ~1,35, воскресенье ~1,1;
- **месяцу**: в марте–мае есть праздники, в майских выходных продажи проседают;
- **часу**: завтрак 7–10 (пик 8–9), обед 12–14, вечер 17–19 (пик 18–19);
- **году**: 2026 против 2025 — рост сети и смена структуры оплаты;
- **кусту**: «куст» делит проходимость — сумма по 3–4 соседним точкам колеблется
  сильнее, чем по одной точке.

Средний чек 350–700 ₽. **Скидок нет**, поэтому `total_amount` = сумма позиций.
Способы оплаты: карта 60%, СБП 25%, наличные 15% — и рост доли СБП с 2025 на
2026 (правдоподобный тренд, на нём строится один из отчётов).

**Разброс между сотрудниками.** Чтобы рейтинг кассиров вообще что-то значил,
выручка за смену у разных людей должна различаться. Поэтому у кассиров:
разные должности (стажёр / кассир / старший смены → разный уровень
выручки и разная скорость обслуживания), разный стаж (`hired_date` — новичок
работает третьим месяцем и продаёт меньше), разный график (2/2 против 5/2 —
отсюда `shifts_week`/`shifts_month` в витрине рейтинга) и разброс по часам
(утренняя смена обслуживает кофе, вечерняя — выпечку и торты).

### 3.3. Наполнение чека

Чек набирается **по категориям**, а не равномерно из меню:

- базовый состав — хлеб (всегда) + один сэндвич или слойка;
- кофе добавляется с вероятностью ~0,45, холодный напиток ~0,12;
- «сладкое» (пирожное/макарон) — с вероятностью ~0,3;
- выпечка (пирожок) — ~0,25;
- торт — редко, ~0,02 (и он сразу поднимает чек до 1000+ ₽);
- количество позиции — 1..4 с убывающими вероятностями.

Из этого и складывается распределение наполненности: большинство чеков — 1–3
позиции, «толстые» чеки (4+) редки, и именно они дают выручку.

Один и тот же товар может встретиться в чеке двумя строками (например, два
капучино) — поэтому у позиции есть `line_no`, а уникальность на уровне позиции
это `(sale_id, line_no)`, а не `(sale_id, product_id)`.

### 3.4. Инструменты

- **Язык:** Python 3, только стандартная библиотека (`random`, `datetime`, `csv`) —
  без pandas: генератор должен запускаться на любой машине без установки
  зависимостей и без virtualenv.
- **Детерминизм:** фиксированный `seed`, записанный в репозитории рядом с
  генератором. Набор данных воспроизводится побайтно — это и есть причина, по
  которой CSV не нужно версионировать.
- **Меню:** держится в репозитории отдельным файлом (`menu.csv`) — из него
  берутся и названия позиций, и цены. Правки меню в одном месте меняют и
  данные, и справочник `dim_product`.
- **Справочники генерируются тем же скриптом:** `dim_cluster` (3 куста),
  `dim_store` (10 точек), `dim_position` (3 должности), `dim_cashier` (~40
  сотрудников с должностями, датами найма и `is_active`), `dim_category`
  (10 категорий), `dim_product` (~53 SKU), `dim_date` (все дни двух периодов с
  `year`/`quarter`/`month`/`week`/`dow`/выходными/праздниками) и `dim_time`
  (24 часа с частями суток).
- **Формат:** UTF-8, разделитель `,`, заголовок в первой строке, даты в ISO-8601.
- **Файлы:** `sales.csv`, `sale_items.csv`, `payments.csv`, `dim_*.csv` — в
  каталоге `docs/phase-2/data/`, который **не** коммитится (в `.gitignore`).
- **Где лежит код:** [`docs/phase-2/scripts/`](./scripts/) —
  `generate-sales.py` (генератор), `schema.sql` (DDL), `menu.csv` (меню),
  `load-data.sh` (загрузка в БД и пересборка витрин), `README.md` (порядок
  работы). В `.gitignore` добавлено исключение `!docs/phase-2/scripts/` —
  учебные скрипты версионируются обычным `git add -A`, в отличие от прочих
  локальных скриптов.

### 3.5. Загрузка в базу

Массовая загрузка — через `COPY`, а не INSERT:

```sh
# на ноде, внутри jail'а
sudo bastille cmd pg createdb hlebushki
sudo bastille cmd pg psql -d hlebushki -c '\copy fact_sale FROM /dev/stdin WITH (FORMAT csv, HEADER true)' < sales.csv
```

Данные генерируются локально на Mac, копируются на ноду (`scp`) и грузятся
внутрь jail'а. Проверка целостности: количество строк в CSV == `count(*)` в БД.

**Порядок загрузки — по внешним ключам.** Сначала справочники, потом факты,
потом строки позиций и платежей:

```sh
for t in dim_cluster dim_store dim_position dim_cashier dim_category dim_product dim_date dim_time; do
  sudo bastille cmd pg psql -d hlebushki -c "\\copy $t FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < "$t.csv"
done
sudo bastille cmd pg psql -d hlebushki -c "\\copy fact_sale FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < sales.csv
sudo bastille cmd pg psql -d hlebushki -c "\\copy fact_sale_item FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < sale_items.csv
sudo bastille cmd pg psql -d hlebushki -c "\\copy fact_payment FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < payments.csv
```

Иначе первая же вставка в `fact_sale` упрётся в FK на ещё не загруженный
`dim_store`.

---

## 4. Отчёты

Девять вопросов Metabase и дашборд с фильтрами «куст» и «период»:

| № | Отчёт | Что показывает | Источник |
|---|---|---|---|
| 1 | **Продажи по кустам, 2025 vs 2026** | Выручка, число чеков, средний чек по месяцам; рост год-к-году | `mv_sales_period` (`period_type='month'`) |
| 2 | **Структура ассортимента** | Доли категорий (хлеб / слойка / сэндвичи / кофе) по кустам | `dim_product` + `fact_sale_item` |
| 3 | **Наполненность чека** | Позиций в чеке, средняя цена позиции, доля «толстых» чеков (4+ позиций) и чеков из одной позиции — по кустам и часам | `mv_basket` |
| 4 | **Состав чека по категориям** | Что кладут в чек: доля хлеба, кофе и сладкого; самые частые комбинации | `mv_basket_mix` |
| 5 | **Способы оплаты: карта / СБП / наличные** | Доли по кустам, динамика 2025 → 2026 | `fact_payment` |
| 6 | **Топ позиций по выручке** | Лидеры сети и аутсайдеры по точкам | `fact_sale_item` |
| 7 | **Сравнение год-к-году** | День к дню, день недели к дню недели, неделя к неделе, месяц к месяцу — с готовой дельтой | `v_yoy_day`, `v_yoy_dow`, `v_yoy_week`, `v_yoy_month` |
| 8 | **Популярный продукт по часам и дням недели** | Что любят в каждый слот (день недели × час): лидер, его доля в слоте, место в рейтинге | `mv_product_popularity` |
| 9 | **Рейтинг кассиров** | Место в сети и в своём кусте (день / неделя / месяц), выручка за смену, доля в выручке точки, перцентиль | `mv_cashier_rating` |

Отчёт 7 — самый «решающий»: дельта год-к-году посчитана **в витрине**, поэтому
в Metabase это просто столбец `revenue_delta_pct`, без единого подзапроса.

**Проверка честности BI:** цифры в дашборде сверяются с прямым SQL-запросом.
Расхождение — не «особенность Metabase», а ошибка модели или витрины. Это
отдельный пункт приёмки: тот же вопрос, заданный в SQL и в Metabase, должен
дать одну и ту же цифру.

---

## 5. Приёмка (тестирование)

- [ ] `psql` в jail'е: все таблицы и витрины на месте, `count(*)` сходится с CSV.
- [ ] Созданы все 6 витрин (`\dm`) и 4 представления (`\dv`): `mv_sales_daily`,
      `mv_sales_period`, `mv_basket`, `mv_basket_mix`, `mv_product_popularity`,
      `mv_cashier_rating`, `v_yoy_day`, `v_yoy_dow`, `v_yoy_week`, `v_yoy_month`.
- [ ] Ссылочная целостность: не бывает фактов без справочников —
      `SELECT count(*) FROM fact_sale s LEFT JOIN dim_store st ON st.id = s.store_id
      WHERE st.id IS NULL` → 0; то же для `dim_cashier` и `dim_product`.
- [ ] YoY сходится вручную: сумма `revenue` за месяц 2026 минус сумма за тот же
      месяц 2025 равна `revenue_delta` из `v_yoy_month` (с точностью до копейки).
- [ ] Рейтинг кассиров осмыслен: у лидера дня `rank_network_day` = 1,
      `percentile_month` лежит в [0; 1], `rev_per_shift_month` различается между
      сотрудниками (иначе рейтинг вырожден в ничью).
- [ ] Популярность по слотам: сумма `slot_share_pct` внутри одного
      (день недели × час) даёт ≈ 100 (с точностью до округления), и лидер слота
      совпадает с ожидаемым (утром — кофе и круассан, вечером — торт).
- [ ] Наполненность: `store_share_pct` кассира не превышает 100 и в среднем
      держится в разумных пределах (15–40 % выручки точки за смену).
- [ ] Metabase отвечает на `:3000` (через SSH-туннель) и проходит первичную настройку.
- [ ] Metabase подключается к PostgreSQL по JDBC `jdbc:postgresql://10.10.10.20:5432/hlebushki`.
- [ ] Шесть вопросов отдают осмысленные цифры; дашборд собирается.
- [ ] Сверка: цифра в Metabase == цифра в прямом SQL.
- [ ] Наполненность: распределение чеков по числу позиций выглядит правдоподобно
      (большинство — 1–3 позиции), «толстые» чеки коррелируют с тортами.
- [ ] Изоляция: из `metabase` не достучаться до `web`; из `web` — до `pg`.
- [ ] Связка разрешена ровно одна: `metabase` → `pg:5432` работает, `web` → `pg:5432` нет.
- [ ] Из jail'а `pg` есть выход в интернет (NAT хоста), но нет доступа к Metabase.
- [ ] Снапшот jail'а `pg` с базой: `bastille snapshot pg before-upgrade` → откат.
- [ ] Генератор воспроизводит тот же CSV с того же seed (проверка по `md5`).

---

## 6. Риски

| Риск | Что делаем |
|---|---|
| **RAM: PG + JVM + ZFS ARC + bhyve** | После апгрейда до 8 ГБ умещается с запасом. Всё равно ограничиваем `vfs.zfs.arc_max` (2 ГБ), задаём `-Xmx1g` для Metabase, `bastille limits` — мягкий |
| **Metabase на BSD OpenJDK: нет GraalVM** | Экспорт в PDF и письма с вложениями не работают. Зафиксировано, не чинится |
| **PostgreSQL в jail без `allow.sysvipc`** | `bastille config pg set allow.sysvipc 1` до `initdb`. Без этого `initdb` падает |
| **Связка jail→jail запрещена ruleset'ом** | Точечное правило PF для `metabase → pg:5432` |
| **Metabase на публичном IP** | По умолчанию доступ через SSH-туннель, `rdr` — осознанным отдельным шагом |
| **CSV 150–200 МБ** | Генератор с фиксированным seed в репозитории, CSV не версионируем, каталог в `.gitignore` |
| **Меню «переехало» вместе с ценами** | Цены зафиксированы на момент копирования; в отчётах они — справочные, а не «текущие» |
| **Данные «слишком красивые»** | Модель спроса с календарём, часовым профилем, наполнением чека по категориям и ростом год-к-году — иначе отчёты бессмысленны |
