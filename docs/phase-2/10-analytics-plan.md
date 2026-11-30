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

### 2.2. Справочники

| Таблица | Ключевые поля | Комментарий |
|---|---|---|
| `dim_cluster` | id, code, name, city | **куст** — группа из 3–4 точек в одном районе/ТЦ |
| `dim_store` | id, code, name, cluster_id, city, address, opened_date, format | 10 точек: 4 + 3 + 3 по кустам |
| `dim_category` | id, code, name, parent_id | 10 категорий из меню |
| `dim_product` | id, sku, name, category_id, unit, list_price | ~53 SKU с ценами из меню |
| `dim_cashier` | id, code, name, store_id | **вымышленные** кассиры |
| `dim_date` | date, dow, is_weekend, is_holiday, week, month, quarter, year | календарь с праздниками |
| `dim_time` | hour, part_of_day | утро/обед/вечер |

### 2.3. Факты

| Таблица | Ключевые поля |
|---|---|
| `fact_sale` | id, sale_no, ts, store_id, cashier_id, order_type, items_count, total_amount, status, refunded_sale_id |
| `fact_sale_item` | id, sale_id, product_id, qty, unit_price, amount |
| `fact_payment` | id, sale_id, method, amount |

`status`: `closed` / `refunded`; `order_type`: `takeaway` / `dine_in`;
`method`: `cash` / `card` / `sbp`.

**Скидок и бонусов в модели нет** — значит, и нет колонок под них: ни
`discount_amount`, ни способа оплаты `loyalty`. Всё, что не моделируем, не
заводим в схему, иначе отчёты будут считать пустоту и создавать ложное
впечатление работающей аналитики. Вернёмся к этому отдельной задачей.

### 2.4. Витрины

**Продажи по дням** — основа для большинства отчётов:

```sql
CREATE MATERIALIZED VIEW mv_sales_daily AS
SELECT s.ts::date AS d, st.store_id, st.cluster_id,
       count(DISTINCT s.id) AS checks,
       sum(s.total_amount) AS revenue,
       sum(s.items_count) AS items
FROM fact_sale s JOIN dim_store st ON st.id = s.store_id
WHERE s.status = 'closed'
GROUP BY 1,2,3;
```

**Наполненность чека** — вторая витрина, ради которой в задаче и появился
раздел «наполненность чеков»:

```sql
CREATE MATERIALIZED VIEW mv_basket AS
SELECT s.ts::date AS d, st.cluster_id, st.store_id,
       count(*)                    AS checks,
       avg(s.items_count)          AS avg_items,      -- позиций в чеке
       avg(s.total_amount)        AS avg_check,      -- средний чек
       avg(s.total_amount / s.items_count) AS avg_item_price,
       count(*) FILTER (WHERE s.items_count = 1)  AS one_item_checks,
       count(*) FILTER (WHERE s.items_count >= 4) AS fat_checks
FROM fact_sale s JOIN dim_store st ON st.id = s.store_id
WHERE s.status = 'closed'
GROUP BY 1,2,3;
```

Третья витрина — **состав чека по категориям** (доля хлеба, кофе и выпечки в
каждом чеке), она же отвечает на вопрос «чем именно наполнен чек»:

```sql
CREATE MATERIALIZED VIEW mv_basket_mix AS
SELECT si.sale_id, c.parent_id AS category, sum(si.amount) AS amount
FROM fact_sale_item si
JOIN dim_product p ON p.id = si.product_id
JOIN dim_category c ON c.id = p.category_id
GROUP BY 1,2;
```

### 2.5. Чего в данных нет

- **Персональных данных**: ни телефонов, ни номеров карт, ни идентификаторов
  клиента. Поля «кассир» — вымышленные имена из генератора.
- **Скидок, бонусов и программ лояльности** — сознательно, см. 2.3.
- **Остатков и списаний**: продажи и транзакции — этого хватает для цели;
  инвентарь — отдельная тема.

---

## 3. Генерация данных

### 3.1. Объём

| Что | Сколько |
|---|---|
| Периоды | март–май 2026 и март–май 2025 (6 месяцев, сравнение год-к-году) |
| Точки | 10 (3 куста: 4 + 3 + 3) |
| Чеков | ~400 на точку в день → ~730 тыс. |
| Строк позиций | ~2,1 млн (в среднем 2,9 позиции на чек) |
| Платежей | ~900 тыс. (в среднем 1,23 способа на чек) |
| CSV на диске | ~150–200 МБ |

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
- **Формат:** UTF-8, разделитель `,`, заголовок в первой строке, даты в ISO-8601.
- **Файлы:** `sales.csv`, `sale_items.csv`, `payments.csv`, `dim_*.csv` — в
  каталоге `docs/phase-2/data/`, который **не** коммитится (в `.gitignore`).
- **Где лежит код:** `docs/phase-2/scripts/generate-sales.py` и
  `docs/phase-2/scripts/schema.sql`. Каталог `scripts/` в репозитории
  игнорируется `.gitignore` («локальные скрипты»), поэтому файлы добавляются
  в git принудительно: `git add -f docs/phase-2/scripts/`.

### 3.5. Загрузка в базу

Массовая загрузка — через `COPY`, а не INSERT:

```sh
# на ноде, внутри jail'а
sudo bastille cmd pg createdb hlebushki
sudo bastille cmd pg psql -d hlebushki -c '\copy fact_sale FROM /dev/stdin WITH (FORMAT csv, HEADER true)' < sales.csv
```

Данные генерируются локально на Mac, копируются на ноду (`scp`) и грузятся
внутрь jail'а. Проверка целостности: количество строк в CSV == `count(*)` в БД.

---

## 4. Отчёты

Шесть вопросов Metabase и дашборд с фильтрами «куст» и «период»:

| № | Отчёт | Что показывает |
|---|---|---|
| 1 | **Продажи по кустам, 2025 vs 2026** | Выручка, число чеков, средний чек по месяцам; рост год-к-году |
| 2 | **Структура ассортимента** | Доли категорий (хлеб / слойка / сэндвичи / кофе) по кустам |
| 3 | **Наполненность чека** | Позиций в чеке, средняя цена позиции, доля «толстых» чеков (4+ позиций) и чеков из одной позиции — по кустам и часам |
| 4 | **Состав чека по категориям** | Что кладут в чек: доля хлеба, кофе и сладкого; самые частые комбинации |
| 5 | **Способы оплаты: карта / СБП / наличные** | Доли по кустам, динамика 2025 → 2026 |
| 6 | **Топ позиций по выручке** | Лидеры сети и аутсайдеры по точкам |

Отчёты 1 и 5 строятся на витрине `mv_sales_daily`, отчёт 3 — на `mv_basket`,
4 — на `mv_basket_mix`, 2 и 6 — на фактах.

**Проверка честности BI:** цифры в дашборде сверяются с прямым SQL-запросом.
Расхождение — не «особенность Metabase», а ошибка модели или витрины. Это
отдельный пункт приёмки: тот же вопрос, заданный в SQL и в Metabase, должен
дать одну и ту же цифру.

---

## 5. Приёмка (тестирование)

- [ ] `psql` в jail'е: все таблицы и витрины на месте, `count(*)` сходится с CSV.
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
