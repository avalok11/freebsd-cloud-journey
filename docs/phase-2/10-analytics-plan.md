# Дни 5–6 — Аналитический контур: PostgreSQL + Metabase в jail'ах, схема БД, генератор, загрузка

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
| CSV | Генератор в репозитории, сам CSV **не версионируем** | ~134 МБ в публичном git — плохая идея; генератор с фиксированным seed воспроизводит набор побайтно |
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
  Metabase» — а это куда интереснее: Metabase на arm64 требует `openjdk25` для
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
│   └── PF: nat для 10.10.10.0/24, rdr 443 → web; связка metabase → pg идёт по L2, без правил
│
└── jail'ы (VNET, все в сети 10.10.10.0/24)
    ├── web       10.10.10.10   nginx            (День 3)
    ├── pg        10.10.10.20   PostgreSQL 17    (День 5)
    └── metabase  10.10.10.21   Metabase, :3000  (День 5)

поток: Metabase (10.10.10.21) ──TCP 5432──▶ PostgreSQL (10.10.10.20)   (по L2, мимо PF)
поток: браузер на Mac ──HTTPS :443──▶ nginx в jail'е web ──▶ Metabase :3000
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
sudo bastille template pg /usr/local/bastille/templates/pg \
  --arg PG_PASSWORD='<пароль metabase>' \
  --arg RO_PASSWORD="$(cat /root/.pg-secrets/ro_pass)"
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


### 1.4. Доступ к Metabase — с Мака через SSH-туннель (первый вариант)

> **С 2026-11-30 основной доступ идёт не через туннель, а через reverse-proxy с
> TLS в jail'е `web` на порту 443 — см. раздел 1.8 ниже.** Туннель остаётся
> запасным способом: ему не нужны ни сертификат, ни публикация порта наружу.

Туннель поднимается на стороне Мака, наружу (в интернет) ничего не
открывается: Metabase остаётся недоступной извне. Тот же приём, которым мы
ходим на `fbsd-2-sel` через jump-host. После поднятия туннеля отчёты видны в
браузере как обычный локальный сайт:

```sh
ssh -L 3000:10.10.10.21:3000 <user>@<публичный-IP-ноды>
# в браузере: http://localhost:3000
```

Если в `~/.ssh/config` есть алиас `fbsd-3-sel` — можно короче:
`ssh -L 3000:10.10.10.21:3000 fbsd-3-sel`.

Публиковать сам Metabase наружу через `rdr` не стоит: у него своя
аутентификация, но отдавать BI в интернет без нужды — лишняя поверхность. Отсюда
развилка: туннель (запасной вариант) либо **reverse-proxy с TLS**, который
отдаёт наружу не Metabase, а nginx — реализовано в 1.8.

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
[`03-vnet-jail.md`](./03-vnet-jail.md) → «Про `net.link.bridge.pfil_*`».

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

- `templates/pg/Bastillefile` — `ARG PG_PASSWORD` (служебная база Metabase) и
  `ARG RO_PASSWORD` (роль `metabase_ro` для `hlebushki`); значения передаются
  при применении через `--arg`;
- `templates/metabase/Bastillefile` — `ARG MB_DB_PASS`;
- `templates/metabase/metabase.conf` — `MB_DB_PASS=CHANGE_ME`.

На ноде настоящие значения — в файлах шаблонов, и это единственное место, где
они лежат. В репозиторий (публичный) секреты не попадают никогда.

### 1.8. Доступ снаружи: reverse-proxy через jail `nginx` (выполнено 2026-11-30)

**Зачем.** Изначально Metabase была доступна с Мака только через SSH-туннель
(`ssh -L 3000:10.10.10.21:3000`, см. 1.4). Для стенда удобнее отдать наружу
**не сам Metabase, а nginx** из jail'а `web` — с TLS и на стандартном порту 443.
Реализовано 2026-11-30; реальный вывод и проверки — в
[`README.md`](./README.md) → «День 5».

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

# --- SAN: DNS-имя + публичный IP ноды ---
# IP в SAN для доступа больше не нужен: nginx закрывает запросы без нужного SNI
# (default_server → return 444). Запись оставлена на случай диагностики.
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

> **2026-12-06: перевыпущены и корень, и серверный сертификат.** Изначально оба
> были созданы без `-utf8`: в Keychain имя CA читалось как
> «Ð¥Ð»ÐµÐ±ÑƒÑˆÐµÐº Lab TLS CA», поле `O` серверного сертификата — так же. После
> перевыпуска в jail `web`: `subject=CN=hlebushki.lab.sel, O=Хлебушек`,
> `issuer=CN=Хлебушек Lab TLS CA, O=lab.sel`. Старые файлы сложены в
> `/usr/local/tlsca/old/`.

> **Альтернатива попроще:** самоподписанный сертификат
> (`openssl req -x509 -newkey rsa:2048 -nodes -keyout ... -out ...`) и доверие к
> нему на Mac. Работает, но не показывает «свою инфраструктуру CA» — а это
> ровно то, чему Фаза 0.1 учила. Поэтому делаем полноценный CA.
>
> **Ключи и сертификаты в репозиторий не попадают** — только на ноду и на Mac.

#### Шаг 2. Доверие на Mac

Корневой CA надо добавить в системный Keychain, иначе браузер и `curl`
предупредят о самоподписанном сертификате. Если корень перевыпускается, старый
надо сначала **удалить** — иначе в Keychain останутся два корня с одинаковым
именем.

```sh
# на Mac: забрать корневой CA с CA-ноды
# (через алиас `fbsd-ca-sel` из ~/.ssh/config — короче и без IP)
scp -J fbsd-3-sel fbsd-ca-sel:/usr/local/tlsca/tlsca.crt ~/

# при перевыпуске корня — удалить старый (SHA-1 берём из вывода find-certificate)
security find-certificate -a -c "Lab TLS CA" -Z /Library/Keychains/System.keychain
sudo security delete-certificate -Z <SHA-1-старого-корня> /Library/Keychains/System.keychain

# добавить новый как доверенный корень
sudo security add-trusted-cert -d -r trustRoot \
  -k /Library/Keychains/System.keychain ~/tlsca.crt

# проверить, что имя читается по-русски и сертификат в системном Keychain
security find-certificate -a -c "Хлебушек Lab TLS CA" \
  /Library/Keychains/System.keychain

# проверить, что системный curl доверяет цепочке
/usr/bin/curl -I https://hlebushki.lab.sel
```

> `curl` из conda/Homebrew-окружения не смотрит macOS Keychain и на наш
> самоподписанный корень отвечает `SSL certificate problem: self-signed
> certificate in certificate chain` — проверять надо системным `/usr/bin/curl`.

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

Обращаться нужно **по имени**: в `nginx.conf` запросы без нужного SNI (по IP, по
чужому имени) попадают в `default_server` и закрываются с `444`.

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

Конфиг в плане не дублируется — источник правды
[`templates/web/nginx.conf`](./templates/web/nginx.conf). Что в нём важно:

- `listen 443 ssl default_server` + `server_name _` + `return 444` — запросы без
  нужного SNI (по IP, по чужому имени) закрываются сразу, до Metabase не доходят;
- именованный сервер `hlebushki.lab.sel` — единственный, который проксирует на
  `10.10.10.21:3000`;
- заголовки `X-Forwarded-Proto` и `X-Forwarded-Host` — без них абсолютные ссылки
  и редиректы Metabase уводят на `:3000` в обход nginx;
- `proxy_http_version 1.1` + `Upgrade`/`Connection` — WebSocket для
  live-обновлений дашбордов.

Применить:

```sh
sudo bastille cmd web service nginx reload      # или restart, если reload не сработал
sudo bastille cmd web service nginx status
```

#### Шаг 6. PF: проброс 443

В `config/fbsd-3-sel/etc/pf.conf` правило для 80 закомментировано, наружу
публикуется только 443 — так же, как на ноде.

```pf
# Проброс 443/tcp в jail `web` — там nginx с сертификатом.
rdr on $ext_if proto tcp to port 443 -> 10.10.10.10 port 443
```

и в фильтрующей секции — разрешение для 80 тоже закомментировано:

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

1. **Суррогатный ключ версии + бизнес-ключ сущности.** У каждой сущности есть
   целочисленный `id` (PK) и человекочитаемый `code`/`sku`. Связи в фактах идут
   по `id`, и это **id конкретной версии**.
2. **SCD Type 2 на трёх справочниках.** `dim_store`, `dim_cashier` и
   `dim_product` хранят **историю версий**: у каждой версии `valid_from`,
   `valid_to`, `is_current` и `status`. Факт ссылается на **id версии,
   действовавшей на дату факта** — поэтому смена статуса точки, повышение
   кассира или изменение цены товара не ломают историю: старые чеки остаются
   привязанными к своей версии.
3. **Справочник не удаляют — его деактивируют.** Отсюда `status` вместо
   удаления строки и FK с `ON DELETE RESTRICT`. Закрытая точка, уволенный
   кассир и выведенная из меню позиция остаются в базе со своей версией.
4. **Календарь — справочник, а не вычисление в запросах.** `dim_date` хранит
   готовые `year`, `quarter`, `month`, `week`, `dow`, признаки выходного и
   праздника.
5. **Время — отдельный справочник суток.** `dim_time` с PK `hour` (0–23) и
   признаком части суток — по нему считается «популярный продукт по часам».
6. **Иерархия категорий — самоссылка.** `dim_category.parent_id` → сама на себя.
   В текущих данных иерархии нет: генератор пишет `parent_id` пустым, все
   10 категорий — корневые. Колонка оставлена под будущую иерархию; витрины и
   отчёты используют **собственную категорию позиции** (`dim_product.category_id`).
7. **Витрины агрегируют по бизнес-ключу, а не по id версии.** Это следствие
   SCD2: у одной точки в разные периоды разные id версий (до ремонта и после),
   и сравнение год-к-году по `store_id` просто не соединилось бы. Поэтому в
   витринах `store_code`, `cashier_code`, `product_sku`.

#### Статусы

| Справочник | Значения `status` |
|---|---|
| `dim_store` | `open`, `suspended_renovation`, `suspended_repair`, `closed_fine`, `closed_permanent` |
| `dim_cashier` | `active`, `fired` |
| `dim_product` | `active`, `inactive` |

Период действия версии — полуинтервал `[valid_from, valid_to)`. Текущая версия
имеет `valid_to = '9999-12-31'` и `is_current = true`.

#### Справочники

| Таблица | PK | FK | Бизнес-ключ | SCD | Комментарий |
|---|---|---|---|---|---|
| `dim_cluster` | `id serial` | — | `code` | нет | **куст** — группа из 3–4 точек в одном районе/ТЦ |
| `dim_store` | `id serial` | `cluster_id → dim_cluster(id)` | `code` | **SCD2** | 10 точек: 4 + 3 + 3 по кустам; версии по сменам статуса |
| `dim_position` | `id serial` | — | `code` | нет | **справочник ролей**: trainee / cashier / senior |
| `dim_cashier` | `id serial` | `store_id → dim_store(id)`, `position_id → dim_position(id)` | `code` | **SCD2** | вымышленные сотрудники: версии по найму, повышению, переводу, увольнению |
| `dim_category` | `id serial` | `parent_id → dim_category(id)` | `code` | нет | 10 категорий из меню; `parent_id` пока пуст — иерархии в данных нет |
| `dim_product` | `id serial` | `category_id → dim_category(id)` | `sku` | **SCD2** | ~53 SKU; версии по изменению цены и выводу из ассортимента |
| `dim_date` | `date date` | — | — | нет | календарь |
| `dim_time` | `hour smallint` | — | — | нет | 0–23 и `part_of_day` |

```sql
CREATE TABLE dim_position (
    id               serial PRIMARY KEY,
    code             text NOT NULL UNIQUE,      -- trainee / cashier / senior
    name             text NOT NULL,
    grade_level      smallint NOT NULL DEFAULT 1,
    base_hourly_rate numeric(10,2)              -- ставка за час, ₽
);

CREATE TABLE dim_cashier (
    id          serial PRIMARY KEY,             -- суррогатный ключ ВЕРСИИ
    code        varchar(20)  NOT NULL,          -- табельный номер (не меняется)
    name        varchar(150) NOT NULL,          -- ФИО на момент действия версии
    store_id    int  NOT NULL REFERENCES dim_store(id),
    position_id int  NOT NULL REFERENCES dim_position(id),
    status      varchar(20)  NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'fired')),
    valid_from  date NOT NULL,
    valid_to    date NOT NULL DEFAULT '9999-12-31',
    is_current  boolean NOT NULL DEFAULT true,
    CONSTRAINT chk_cashier_dates CHECK (valid_from <= valid_to)
);

-- у одного сотрудника может быть только одна текущая запись
CREATE UNIQUE INDEX uq_dim_cashier_current
    ON dim_cashier (code) WHERE is_current = true;
```

**Дата найма отдельным полем не хранится** — это `valid_from` самой первой
версии сотрудника. Так у новичка видно стаж: у человека, работающего третий
месяц, выручка за смену не сравнима с опытным сотрудником. `base_hourly_rate` у
должности — точка опоры для отчёта «выручка на час ставки», если понадобится.

Полные DDL всех трёх SCD2-справочников с частичными индексами —
в [`scripts/schema.sql`](./scripts/schema.sql).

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
        text code
        text name
        int  cluster_id FK
        text city
        text address
        date opened_date
        text format
        text status
        date valid_from
        date valid_to
        bool is_current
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
        text code
        text name
        int  store_id FK
        int  position_id FK
        text status
        date valid_from
        date valid_to
        bool is_current
    }
    dim_category {
        int  id PK
        text code UK
        text name
        int  parent_id FK
    }
    dim_product {
        int     id PK
        text    sku
        text    name
        int     category_id FK
        text    unit
        numeric list_price
        text    status
        date    valid_from
        date    valid_to
        bool    is_current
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

-- SCD2: у одной сущности может быть только одна текущая версия
CREATE UNIQUE INDEX uq_dim_store_current   ON dim_store   (code) WHERE is_current = true;
CREATE UNIQUE INDEX uq_dim_cashier_current ON dim_cashier (code) WHERE is_current = true;
CREATE UNIQUE INDEX uq_dim_product_current ON dim_product (sku)  WHERE is_current = true;

-- поиск версии, действовавшей на дату (point-in-time)
CREATE INDEX idx_store_versions   ON dim_store   (code, valid_from, valid_to);
CREATE INDEX idx_cashier_versions ON dim_cashier (code, valid_from, valid_to);
CREATE INDEX idx_product_versions ON dim_product (sku,  valid_from, valid_to);

-- актуальные активные записи — для витрин и генератора
CREATE INDEX idx_dim_store_open      ON dim_store   (cluster_id, code) WHERE is_current = true AND status = 'open';
CREATE INDEX idx_dim_cashier_active  ON dim_cashier (store_id, code)   WHERE is_current = true AND status = 'active';
CREATE INDEX idx_dim_product_active  ON dim_product (category_id, sku) WHERE is_current = true AND status = 'active';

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
сборке, а Metabase читает их как обычные таблицы.

Отдельного скрипта сборки витрин нет и не требуется: DDL всех шести витрин и
четырёх представлений лежит в [`scripts/schema.sql`](./scripts/schema.sql)
(`CREATE MATERIALIZED VIEW` / `CREATE VIEW`), а пересборка после загрузки
данных — `REFRESH MATERIALIZED VIEW` в
[`scripts/load-data.sh`](./scripts/load-data.sh) (шаг 3). Порядок применения:
`schema.sql` → `load-data.sh`.

Все шесть витрин считаются **напрямую из фактов и справочников** и друг от друга
не зависят. Зависимость есть только у представлений `v_yoy_*`: `v_yoy_day`
строится поверх `mv_sales_daily`, остальные три — поверх `mv_sales_period`.

**Во всех витринах учитываются только чеки со `status = 'closed'`** — возвраты
оформлены отдельными чеками и в аналитику не попадают.

> **Источник правды по витринам — [`scripts/schema.sql`](./scripts/schema.sql).**
> Здесь описание «что за витрина и почему такая»; полный DDL в плане не
> дублируется, чтобы не было двух расходящихся копий.

**Общее правило для всех витрин:** агрегация идёт по **бизнес-ключу**
(`store_code`, `cashier_code`, `product_sku`), а не по `id` версии. Иначе одна и
та же точка до и после ремонта имела бы разные `store_id`, и сравнение
год-к-году не соединилось бы — `revenue_prev` был бы `NULL`.

#### `mv_sales_daily` — продажи по дням

`(d, store_code, store_name, cluster_id) → checks, revenue, items`. База для
`v_yoy_day` (день к дню прошлого года). `mv_sales_period` из неё не строится —
она считает периоды напрямую из фактов.

#### `mv_sales_period` — периоды и сравнение год-к-году

Одна витрина на три гранулярности (`dow` — день недели внутри года, `week` —
календарная неделя, `month` — календарный месяц). Ключ периода — пара
`(period_type, year, period_num)`, где `period_num` = `dow` / `week` / `month`.

Главное — **колонки год-к-году считаются прямо в витрине** (self-join по сдвигу
года и `store_code`), поэтому в Metabase не нужно писать ни одного подзапроса:
`revenue_prev`, `revenue_delta`, `revenue_delta_pct`, `checks_prev`,
`checks_delta_pct`.

**Дельту можно свободно суммировать по кусту:** `delta = current − previous`
линейна по аддитиву, поэтому сумма дельт по кусту равна дельте суммы.

#### Представления под четыре сравнения

Тонкие представления поверх витрин — чтобы в Metabase выбирать понятное
название, а не «period_type = 'dow' AND ...»:

| Представление | Что сравнивает | Ключ соединения |
|---|---|---|
| `v_yoy_day` | календарный день к календарному дню прошлого года | `(d − 1 year, store_code)` |
| `v_yoy_dow` | день недели к дню недели прошлого года | `(year − 1, dow, store_code)` |
| `v_yoy_week` | неделя к неделе прошлого года | `(year − 1, week, store_code)` |
| `v_yoy_month` | месяц к месяцу прошлого года | `(year − 1, month, store_code)` |

> **Нюанс календарной недели.** Неделя определяется ISO-неделей
> (`dim_date.week`), а год в витрине — календарный. На границе года (неделя,
> попавшая на два года) сравнение уедет на неделю; для наших данных (март–май)
> это не проявляется, но для полного года придётся считать `year` как ISO-год.

#### `mv_product_popularity` — популярный продукт по часам и дням недели

`(d, dow, hour, store_code, product_sku, product_name) → qty, revenue, checks`
плюс оконные `slot_revenue`, `slot_share_pct`, `rank_in_slot`, `rank_in_hour`.

Отвечает на вопрос «что и когда любят»: в понедельник в 8 утра лидирует круассан
классический, в субботу в 18 — торт «Наполеон».

**Осторожно с `slot_share_pct`.** Окно считается по `(dow, hour)` **без разреза
по дате и точке**, а строки витрины — это `(d, dow, hour, точка, товар)`.
Поэтому `slot_share_pct` — доля конкретной строки в выручке всего слота, а не
доля товара в слоте. Для отчёта «доля товара в слоте» нужно агрегировать
витрину по `(dow, hour, product_sku)` и считать долю уже в отчёте.

То же касается `rank_in_slot`: ранг считается по выручке одной строки, поэтому
в лидеры выходят самые дорогие позиции, а не самые популярные, и при одинаковой
выручке ранг 1 получают сразу несколько строк (проверено 2026-12-06).

#### `mv_basket` — наполненность чека

`(d, store_code, cluster_id) → checks, avg_items, avg_check, avg_item_price,
one_item_checks, fat_checks`. `fat_checks` — чеки с 4+ позициями, именно они
дают основную выручку.

#### `mv_basket_mix` — состав чека по категориям

`(sale_id, category_id) → amount`, где `category_id` — **собственная категория
позиции** (`dim_product.category_id`), а не `parent_id`. Отвечает на вопрос «чем
именно наполнен чек»; название категории берётся join'ом с `dim_category`.

#### `mv_cashier_rating` — рейтинг кассиров

Витрина объединяет продажи кассиров по дням, а оконными функциями сразу считает
выручку за день, неделю и месяц, средний чек за день и выручку за смену
(без схлопывания строк), место кассира в рейтинге внутри своего куста и по всей
сети, и долю выручки кассира в выручке его пекарни за день.

Ключевые колонки: `cashier_code`, `cashier_name`, `position_name`,
`grade_level`, `checks_day`, `rev_day`, `avg_check_day`, `avg_items_day`,
`store_share_pct`, `rev_week`, `shifts_week`, `rev_per_shift_week`, `rev_month`,
`shifts_month`, `rev_per_shift_month`, `rank_network_day`, `rank_cluster_day`,
`rank_network_week`, `rank_network_month`, `percentile_month`.

**Почему это ложится на дашборды Metabase:**

- **Честное сравнение смен.** Кассиры работают по разным графикам (2/2 против
  5/2). Оконная `count(dc.d) OVER (...)` сама считает число рабочих дней кассира
  в неделе и месяце, поэтому рейтинг строится по средней выручке за смену
  (`rev_per_shift_month`), а не по валу.
- **Два уровня сравнения.** `rank_network_*` — топ продажников всей сети,
  `rank_cluster_*` — лидер внутри конкретного куста.
- **Вклад в смену.** `store_share_pct` показывает, какую долю выручки точки
  закрыл конкретный сотрудник.
- **Атрибуты сотрудника — на дату чека.** `position_name` и `cashier_name`
  берутся из версии, действовавшей в день чека, а не из актуальной: иначе
  рейтинг за март показывал бы кассира уже с повышением, которого тогда ещё не
  было.
- **Простые запросы.** Никаких подзапросов: выбираем фильтр `d = вчера` (или
  `month = текущий месяц`) и сортируем по `rank_network_day` либо
  `rank_network_month`.

**Оговорка по `shifts_*`.** Считаются дни, в которые у кассира **были продажи**,
а не все смены по графику. Для кассира с недельным отпуском это занижает
`rev_per_shift`. Точный «сменный» KPI требует отдельного справочника расписания —
это осознанно оставлено за рамками модели.

**Оговорка по `percentile_month`.** Перцентиль считается по строкам витрины
(день × кассир), а `rev_month` у сотрудника повторяется в каждой его дневной
строке. Поэтому `percentile_month` нельзя читать как «место кассира среди
кассиров» — для отчёта нужен `DISTINCT` по кассиру или агрегация.

#### Порядок сборки и пересборки

| Шаг | Объект | Зависит от |
|---|---|---|
| 1 | таблицы и индексы | — (DDL в `schema.sql`) |
| 2 | загрузка данных | справочники → факты; `load-data.sh`, шаги 1–2 |
| 3 | `mv_sales_daily`, `mv_sales_period`, `mv_basket`, `mv_basket_mix`, `mv_product_popularity`, `mv_cashier_rating` | факты + справочники; между собой не зависят |
| 4 | `v_yoy_day`, `v_yoy_dow`, `v_yoy_week`, `v_yoy_month` | `v_yoy_day` ← `mv_sales_daily`; остальные ← `mv_sales_period` |

Витрины **не обновляются автоматически**: пересборка — явное действие
(`REFRESH MATERIALIZED VIEW`; в `load-data.sh` это шаг 3), иначе отчёт может
показать данные разной свежести. `dim_date` и `dim_time` — справочники, они
приходят из генератора вместе с остальными.

## 3. Генерация данных

### 3.1. Объём

Фактический прогон генератора (seed 20260301, полный объём):

| Что | Сколько |
|---|---|
| Периоды | март–май 2026 и март–май 2025 (184 дня, сравнение год-к-году) |
| Точки | 10 (3 куста: 4 + 3 + 3); **15 версий** — `ST-03` ремонт, `ST-06` закрыта по штрафам с 2026-05-15, `ST-07` реновация |
| Сотрудники | 40 человек, **51 версия** — найм, повышения, переводы, увольнения |
| Товары | 53 SKU, **106 версий** — повышение цен с 2026-05-01 и вывод `CLD-AMT-075` из ассортимента |
| Чеков | **654 612** (включая возвраты), в среднем ~380 на точку в день |
| Строк позиций | **1 895 412** (в среднем 2,9 позиции на чек) |
| Платежей | **738 761** (в среднем 1,13 способа на чек) |
| CSV на диске | **134 МБ** |
| Время генерации | ~7 секунд на ноутбуке |

Точка `ST-10` открылась в сентябре 2025, поэтому в марте–мае 2025 её ещё не было:
сравнение «сеть 2026 против сети 2025» показывает рост, часть которого — это
расширение сети, а не рост продаж на точку. Сравнение по **кусту** корректно.

Закрытая по штрафам `ST-06` и ремонт `ST-03` дают в отчётах не только рост:
точка `ST-06` в мае 2026 перестаёт приносить выручку — это видно в витринах как
отсутствие строк, а не как нули.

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
выручки и разная скорость обслуживания), разный стаж (новичок работает третьим месяцем
и продаёт меньше; дата найма — это `valid_from` первой версии сотрудника), разный график (2/2 против 5/2 —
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
  сотрудников; версии по найму, повышению, переводу и увольнению, `status`
  вместо `is_active`, дата найма — `valid_from` первой версии), `dim_category`
  (10 категорий), `dim_product` (~53 SKU), `dim_date` (все дни двух периодов с
  `year`/`quarter`/`month`/`week`/`dow`/выходными/праздниками) и `dim_time`
  (24 часа с частями суток).
- **Формат:** UTF-8, разделитель `,`, заголовок в первой строке, даты в ISO-8601.
- **Файлы:** `fact_sale.csv`, `fact_sale_item.csv`, `fact_payment.csv`, `dim_*.csv` — в
  каталоге `docs/phase-2/data/`, который **не** коммитится (в `.gitignore`).
- **Где лежит код:** [`docs/phase-2/scripts/`](./scripts/) —
  `generate-sales.py` (генератор), `schema.sql` (DDL), `menu.csv` (меню),
  `load-data.sh` (загрузка в БД и пересборка витрин), `README.md` (порядок
  работы). В `.gitignore` добавлено исключение `!docs/phase-2/scripts/` —
  учебные скрипты версионируются обычным `git add -A`, в отличие от прочих
  локальных скриптов.

### 3.5. Загрузка в базу

Массовая загрузка — через `\copy`, а не INSERT: клиент читает файл на хосте и
отдаёт поток на stdin, серверу доступ к файловой системе хоста не нужен.

```sh
# на ноде; команда выполняется внутри jail'а pg
# роль указываем явно: bastille cmd выполняет команду от root, а без -U psql и
# createdb подключаются ролью root, которой в кластере нет
sudo bastille cmd pg createdb -U postgres hlebushki
sudo bastille cmd pg psql -U postgres -d hlebushki -c '\copy fact_sale FROM /dev/stdin WITH (FORMAT csv, HEADER true)' < fact_sale.csv
```

Данные генерируются локально на Mac, копируются на ноду (`scp`) и грузятся
внутрь jail'а. Проверка целостности: количество строк в CSV == `count(*)` в БД.

**Порядок загрузки — по внешним ключам.** Сначала справочники, потом факты,
потом строки позиций и платежей:

```sh
for t in dim_cluster dim_store dim_position dim_cashier dim_category dim_product dim_date dim_time; do
  sudo bastille cmd pg psql -U postgres -d hlebushki -c "\\copy $t FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < "$t.csv"
done
sudo bastille cmd pg psql -U postgres -d hlebushki -c "\\copy fact_sale FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < fact_sale.csv
sudo bastille cmd pg psql -U postgres -d hlebushki -c "\\copy fact_sale_item FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < fact_sale_item.csv
sudo bastille cmd pg psql -U postgres -d hlebushki -c "\\copy fact_payment FROM /dev/stdin WITH (FORMAT csv, HEADER true)" < fact_payment.csv
```

Иначе первая же вставка в `fact_sale` упрётся в FK на ещё не загруженный
`dim_store`.

---

## 4. Отчёты

Вынесено в отдельный файл — [`11-metabase-reports.md`](./11-metabase-reports.md):
базовая настройка Metabase, роль для чтения и подключение к БД «Хлебушек»,
инструкция по сборке девяти вопросов и дашборда, сверка с прямым SQL,
ограничения и чек-лист Дня 7.

---

## 5. Приёмка (тестирование)

Отметки: ✅ — проверено выводом команд с ноды (дата), ⬜ — проверить.
Весь SQL — от роли `postgres`:
`sudo bastille cmd pg psql -U postgres -d hlebushki -c "..."` (без `-U` клиент
упадёт на роли `root`).

### 5.1. Схема и загрузка

**✅ Объекты БД (2026-12-05).** `\dt` — 11 таблиц, `\dm` — 6 материализованных
витрин, `\dv` — 4 представления, владелец `postgres`.

**✅ Объёмы фактов (2026-12-05).** 654 612 чеков, 1 895 412 позиций, 738 761
платёж — сходится с CSV (в файле на строку больше: заголовок).

**✅ Справочники и версии (2026-12-05).** 15 версий точек, 51 версия кассиров,
106 версий товаров, 184 даты, 10 категорий, 3 куста, 3 должности, 24 часа.

**✅ Статусы чеков (2026-12-05).** `closed` 649 427, `refunded` 5 185.

**✅ Sequences сдвинуты после загрузки (2026-12-06).** В CSV id'ы явные,
`load-data.sh` сдвигает последовательности; `last_value` равен `max(id)` во всех
трёх таблицах.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select last_value from fact_sale_id_seq)       as sale_seq,
       (select max(id)     from fact_sale)            as sale_max,
       (select last_value from fact_sale_item_id_seq) as item_seq,
       (select max(id)     from fact_sale_item)       as item_max,
       (select last_value from fact_payment_id_seq)   as pay_seq,
       (select max(id)     from fact_payment)         as pay_max;"
```

Факт (2026-12-06): 654 612 = 654 612, 1 895 412 = 1 895 412, 738 761 = 738 761.

### 5.2. SCD Type 2

**✅ Одна текущая версия на бизнес-ключ (2026-12-05).** Дублей текущих записей 0.

**✅ Чеки внутри действия версий (2026-12-05).** Полуинтервал
`[valid_from, valid_to)`, нарушений 0.

**✅ Цена позиции равна `list_price` версии (2026-12-05).** Расхождений 0.

**✅ Цепочки версий точек (2026-12-05).** `ST-07` — 3 версии, `ST-03` — 3,
`ST-06` — 2, остальные по одной.

**✅ Точка в статусе не `open` чеков не создаёт (2026-12-06).** Чеков на
версиях со статусом не `open` (ремонт `ST-03`, реновация `ST-07`, закрытие
`ST-06` с 2026-05-15) — 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) as checks_on_non_open
from fact_sale s join dim_store st on st.id = s.store_id
where st.status <> 'open';"
```

Факт (2026-12-06): 0.

**✅ Уволенный кассир не работает (2026-12-06).** Чеков на версиях со статусом
`fired` — 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) as checks_by_fired
from fact_sale s join dim_cashier c on c.id = s.cashier_id
where c.status = 'fired';"
```

Факт (2026-12-06): 0.

**✅ Выведенная из меню позиция не попадает в чеки (2026-12-06).** Позиций на
неактивных версиях товара (`CLD-AMT-075` выведен с 2026-04-01) — 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select count(*) as items_on_inactive
from fact_sale_item si join dim_product p on p.id = si.product_id
where p.status = 'inactive';"
```

Факт (2026-12-06): 0.

### 5.3. Ссылочная целостность

**✅ Факты без справочников (2026-12-06).** Все четыре счётчика — 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select count(*) from fact_sale s left join dim_store   st on st.id  = s.store_id   where st.id  is null) as no_store,
       (select count(*) from fact_sale s left join dim_cashier c  on c.id   = s.cashier_id where c.id   is null) as no_cashier,
       (select count(*) from fact_sale s left join dim_date    d  on d.date = s.date_id    where d.date is null) as no_date,
       (select count(*) from fact_sale s left join dim_time    t  on t.hour = s.hour       where t.hour is null) as no_hour;"
```

Факт (2026-12-06): 0 / 0 / 0 / 0.

**✅ Позиции, платежи и возвраты (2026-12-06).** Все четыре счётчика — 0.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select count(*) from fact_sale_item si left join fact_sale   s on s.id = si.sale_id    where s.id is null) as item_no_sale,
       (select count(*) from fact_sale_item si left join dim_product p on p.id = si.product_id where p.id is null) as item_no_product,
       (select count(*) from fact_payment   p  left join fact_sale   s on s.id = p.sale_id     where s.id is null) as pay_no_sale,
       (select count(*) from fact_sale s left join fact_sale r on r.id = s.refunded_sale_id
         where s.refunded_sale_id is not null and r.id is null) as bad_refund;"
```

Факт (2026-12-06): 0 / 0 / 0 / 0.

### 5.4. Витрины

**✅ Все шесть собраны и непустые (2026-12-05).** `mv_sales_daily` 1 532 строки,
`mv_sales_period` 438, `mv_basket` 1 532, `mv_basket_mix` 1 882 932,
`mv_product_popularity` 763 703, `mv_cashier_rating` 3 058.

**✅ `mv_basket_mix`: категория не NULL (2026-12-05).** Строк с
`category_id IS NULL` — 0. Всего 1 882 932 — ровно столько пар
`(sale_id, category_id)` получается по чекам со `status = 'closed'`.

**✅ Возвраты не попадают в витрины (2026-12-06).** Сумма `checks` в
`mv_sales_daily` и в `mv_basket` равна числу закрытых чеков — 649 427.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select sum(checks) from mv_sales_daily)                   as checks_daily,
       (select sum(checks) from mv_basket)                        as checks_basket,
       (select count(*)     from fact_sale where status='closed') as closed_facts;"
```

Факт (2026-12-06): 649 427 / 649 427 / 649 427.

**✅ Сравнение год-к-году сходится с ручным расчётом (2026-12-06).** Сравнивать
надо **суммы**, а не `sum(revenue_delta)`: у точки `ST-10`, которой в 2025 году
ещё не было, `revenue_prev` равен NULL и в сумму дельт не попадает.

```sh
# из представления
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select sum(revenue) as cur, sum(revenue_prev) as prev
from v_yoy_month where year = 2026 and month = 5;"

# вручную из фактов
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select (select sum(total_amount) from fact_sale s join dim_date d on d.date = s.date_id
         where s.status = 'closed' and d.year = 2026 and d.month = 5) as cur_manual,
       (select sum(total_amount) from fact_sale s join dim_date d on d.date = s.date_id
         where s.status = 'closed' and d.year = 2025 and d.month = 5) as prev_manual;"
```

Факт (2026-12-06): `cur` = `cur_manual` = 71 876 178,00; `prev` = `prev_manual` =
50 340 605,00 — до копейки.

**✅ Построчная сверка дельты (2026-12-06).** В представлениях `v_yoy_*` колонки
`revenue_delta` нет — только `revenue_delta_pct`; абсолютная дельта лежит в
`mv_sales_period`. По `v_yoy_month` дельты в процентах сошлись с ручным расчётом;
у `ST-10` `revenue_prev`, `revenue_delta_pct` и ручная дельта — NULL (точки не
было в 2025 году, это не ноль).

Абсолютную дельту построчно можно сверить так:

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select store_code, revenue, revenue_prev, revenue_delta,
       round(revenue - revenue_prev, 2) as delta_manual
from mv_sales_period
where period_type = 'month' and year = 2026 and period_num = 5
order by store_code;"
```

Ожидание: `revenue_delta` = `delta_manual` у всех точек, кроме `ST-10`.

**✅ Рейтинг кассиров не вырожден (2026-12-06).** Лидер дня 2026-05-20 —
`EMP-018` Нестерова Лидия, 243 127,00 ₽, `rank_network_day` = 1.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select d, cashier_code, cashier_name, rev_day, rank_network_day
from mv_cashier_rating where d = DATE '2026-05-20' and rank_network_day = 1;

select min(percentile_month) as p_min, max(percentile_month) as p_max,
       min(rev_per_shift_month) as rps_min, max(rev_per_shift_month) as rps_max,
       count(distinct rev_per_shift_month) as distinct_rps
from mv_cashier_rating where year = 2026 and month = 5;"
```

Факт (2026-12-06): лидер один; `p_min` = 0,00, `p_max` = 0,96; `distinct_rps` = 39
— выручка за смену различается, рейтинг не вырожден.

**Про `percentile_month`.** Значение лежит в [0; 1], но считается по строкам
витрины (день × кассир), а `rev_month` у сотрудника повторяется в каждой его
дневной строке. Читать его как «место кассира среди кассиров» нельзя — для
отчёта нужен `DISTINCT` по кассиру или агрегация.

**✅ Доля кассира в выручке точки (2026-12-06).**

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select min(store_share_pct) as min_share, max(store_share_pct) as max_share,
       round(avg(store_share_pct), 1) as avg_share,
       round(count(*)::numeric / count(distinct (d, store_code)), 2) as cashiers_per_store_day
from mv_cashier_rating where d = DATE '2026-05-20';"
```

Факт (2026-12-06): минимум 10,2 %, максимум 100,0 % (в точке-день работал один
кассир), среднее 52,9 % при 1,89 кассира на точку в день — как и ожидалось.

**✅ Популярность по слотам (2026-12-06).** Окно в витрине считается по
`(dow, hour)` без разреза по дате и точке: `sum(revenue)` строк слота совпал с
`slot_revenue` во всех проверенных слотах.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select dow, hour, round(sum(revenue), 2) as slot_sum, round(max(slot_revenue), 2) as slot_total
from mv_product_popularity group by 1, 2 order by 1, 2 limit 10;"
```

Факт (2026-12-06): `slot_sum` = `slot_total` во всех десяти проверенных слотах
(например, 2 801 487,00 и 5 007 150,00).

**Про `rank_in_slot`.** Ранг считается по выручке **одной строки**
(дата × точка × товар), поэтому в лидеры слота выходят самые дорогие позиции, а
не самые популярные: в понедельник в 7–9 утра лидирует «Пирог с лососем»
(4 928,00 и 7 392,00 ₽ за строку). Кроме того, `dense_rank` при одинаковой
выручке даёт ранг 1 сразу нескольким строкам — лидеров в слоте может быть
несколько. Для отчёта «что любят в слот» витрину нужно агрегировать по
`(dow, hour, product_sku)` и ранжировать уже суммы. Ожидание «утром лидируют кофе
и круассан» из первой версии инструкции было неверным.

**✅ Распределение чеков по числу позиций (2026-12-06).**

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select items_count, count(*) as checks from fact_sale where status = 'closed'
group by 1 order by 1;"
```

Факт (2026-12-06): 1 — 40 150, 2 — 190 115, 3 — 251 022, 4 — 134 123,
5 — 31 170, 6 — 2 786, 7 — 60, 8 — 1. Чеки на 1–3 позиции — 481 287 из 649 427
(74 %), «толстые» (4+) — 168 140 (26 %).

**✅ Доля чеков с тортом: «толстые» против всех (2026-12-06).** Среди чеков на
4+ позиции доля с тортом — 4,9 %, среди всех — 2,0 %.

```sh
sudo bastille cmd pg psql -U postgres -d hlebushki -c "
select
  round(100.0 * count(*) filter (where has_tort and items_count >= 4)
        / count(*) filter (where items_count >= 4), 1) as tort_share_fat,
  round(100.0 * count(*) filter (where has_tort) / count(*), 1) as tort_share_all
from (select s.id, s.items_count, bool_or(c.code = 'tort') as has_tort
      from fact_sale s
      join fact_sale_item si on si.sale_id = s.id
      join dim_product p     on p.id = si.product_id
      join dim_category c    on c.id = p.category_id
      where s.status = 'closed'
      group by 1, 2) t;"
```

Факт (2026-12-06): 4,9 % против 2,0 % — «толстые» чеки действительно чаще
содержат торт. Код категории «Торты» — `tort`, «Пирожные» — `cakes`.

### Итог

**Раздел закрыт 2026-12-06.** Проверены все пункты 5.1–5.4:

- **5.1 Схема и загрузка** — объекты БД, объёмы фактов, справочники и версии,
  статусы чеков, sequences сдвинуты;
- **5.2 SCD Type 2** — одна текущая версия на бизнес-ключ, чеки внутри действия
  версий, цены из версий, цепочки версий точек, чеки на не-`open` версиях,
  уволенные кассиры, выведенные из меню позиции;
- **5.3 Ссылочная целостность** — факты без справочников, позиции, платежи,
  ссылки возвратов;
- **5.4 Витрины** — все шесть собраны, `mv_basket_mix` без NULL, возвраты не
  попадают, год-к-году, рейтинг кассиров, доля кассира, слоты, распределение
  чеков, доля чеков с тортом.

Проверки BI и стенда вынесены в
[`11-metabase-reports.md`](./11-metabase-reports.md) → раздел 8 «Чек-лист
Дня 7» (подразделы 8.1 и 8.2).

---

## Шаги и результат Дня 5

**Цель:** поднять два jail'а аналитики — `pg` (`10.10.10.20`) и `metabase`
(`10.10.10.21`) — и связать их так, чтобы Metabase работала поверх нашей БД.

План дня — в разделе 1 «Архитектура» этого файла.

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

Подробный разбор — в [`03-vnet-jail.md`](./03-vnet-jail.md) →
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

План — в разделе 1.8 «Доступ снаружи» этого файла,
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

## 6. Риски

| Риск | Что делаем |
|---|---|
| **RAM: PG + JVM + ZFS ARC + bhyve** | После апгрейда до 8 ГБ умещается, но впритык (~7 ГБ, см. 1.6). Ограничиваем `vfs.zfs.arc_max` (2 ГБ), держим `-Xmx3g` для Metabase (как в `templates/metabase/metabase.conf`), `bastille limits` — мягкий |
| **Metabase на BSD OpenJDK: нет GraalVM** | Экспорт в PDF и письма с вложениями не работают. Зафиксировано, не чинится |
| **PostgreSQL в jail без `allow.sysvipc`** | `bastille config pg set allow.sysvipc 1` до `initdb`. Без этого `initdb` падает |
| **Связка jail→jail** | Правило PF не нужно и не поможет: jail'ы в одном мосту ходят друг к другу по L2, мимо inet-фильтра хоста. Изоляции jail→jail нет — доступ к БД держится на `pg_hba.conf` и пароле (см. 1.5) |
| **Metabase снаружи** | Публикуется не Metabase, а nginx в jail'е `web` на 443 с TLS; порт 3000 наружу не открыт. SSH-туннель остаётся запасным вариантом (см. 1.4, 1.8) |
| **CSV ~134 МБ** | Генератор с фиксированным seed в репозитории, CSV не версионируем, каталог в `.gitignore` |
| **Меню «переехало» вместе с ценами** | Цены зафиксированы на момент копирования; в отчётах они — справочные, а не «текущие» |
| **Данные «слишком красивые»** | Модель спроса с календарём, часовым профилем, наполнением чека по категориям и ростом год-к-году — иначе отчёты бессмысленны |
