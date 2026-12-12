# День 7 — Metabase: jail, связка с БД и доступ снаружи

**Дата:** 2026-11-29 … 2026-11-30 · **Статус:** выполнен

Поднимаем jail `metabase`, связываем его с `pg` и публикуем снаружи через
reverse-proxy с TLS. Схема БД и данные — в
[`06-analytics-postgresql-plan.md`](./06-analytics-postgresql-plan.md), отчёты — в
[`08-metabase-reports.md`](./08-metabase-reports.md).

## Контекст

### 1. Архитектура: Metabase

#### 1.3. Jail `metabase` — Metabase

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

#### 1.4. Доступ к Metabase — с Мака через SSH-туннель (первый вариант)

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

#### 1.5. Связь между jail'ами: правило PF не нужно и не поможет

Изначально план предполагал точечное правило для связки БД↔BI:

```pf
# Metabase ходит в PostgreSQL: ровно одна связка, ровно один порт
pass in on $jail_if from 10.10.10.21 to 10.10.10.20 port 5432 keep state
```

**На Дне 5 (2026-11-29) выяснилось, что оно не нужно: связь работает и без него.**
Причина — L2-природа трафика между jail'ами в одном мосте: оба в подсети
`10.10.10.0/24`, кадр идёт напрямую по MAC-адресу соседа, минует IP-стек хоста
и не попадает под inet-правила PF. Подробный разбор — в
[`04-vnet-jail.md`](./04-vnet-jail.md) → «Про `net.link.bridge.pfil_*`».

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

#### 1.8. Доступ снаружи: reverse-proxy через jail `nginx` (выполнено 2026-11-30)

**Зачем.** Изначально Metabase была доступна с Мака только через SSH-туннель
(`ssh -L 3000:10.10.10.21:3000`, см. 1.4). Для стенда удобнее отдать наружу
**не сам Metabase, а nginx** из jail'а `web` — с TLS и на стандартном порту 443.
Реализовано 2026-11-30; реальный вывод и проверки — в
[`README.md`](./README.md) → «День 6».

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

##### Шаг 1. TLS-сертификат: наш SSH-CA для этого не годится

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

##### Шаг 2. Доверие на Mac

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

##### Шаг 3. Имя → адрес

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

##### Шаг 4. Положить сертификат и ключ в jail `web`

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

##### Шаг 5. Конфигурация nginx в jail `web`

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

##### Шаг 6. PF: проброс 443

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

Применять — **с автооткатом по таймеру**, как в Шаге 3 Дня 4:

```sh
sudo cp /etc/pf.conf /etc/pf.conf.bak-$(date +%Y%m%d-%H%M)
BAK=/etc/pf.conf.bak-$(date +%Y%m%d-%H%M)
sudo sh -c "(sleep 180; pfctl -f $BAK) >/dev/null 2>&1 &"
sudo pfctl -nf /etc/pf.conf && sudo pfctl -f /etc/pf.conf
# новая SSH-сессия для проверки, затем:
sudo pkill -f "sleep 180; pfctl -f $BAK"
```

##### Шаг 7. Проверки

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

##### Шаг 8. Откат

```sh
# убрать rdr 443 и pass для 443 из /etc/pf.conf, затем
sudo pfctl -nf /etc/pf.conf && sudo pfctl -f /etc/pf.conf
# nginx вернуть на :80 или остановить
sudo bastille cmd web service nginx stop
```

##### Нюансы, о которых надо знать заранее

| Нюанс | Что сделать |
|---|---|
| Metabase отдаёт **абсолютные ссылки** и редиректы | Проксировать `X-Forwarded-Proto` и `X-Forwarded-Host` — иначе редирект уведёт на `10.10.10.21:3000` |
| Metabase держит **WebSocket** для live-обновлений | `proxy_http_version 1.1` + заголовки `Upgrade`/`Connection` |
| `listen 443 ssl` требует **сертификат и ключ** с правами | Ключ — `chmod 600`, владелец `root` (nginx master работает от root, воркеры — от `www`) |
| **Время на ноде** должно быть верным, иначе TLS ругается | `ntpd` на ноде уже включён (День 0) |
| **Порт 3000** остаётся доступен **внутри** jail-сети | Это нормально: он в подсети `10.10.10.0/24`; снаружи закрыт, потому что `rdr` для него не заведён |
| `memoryuse 4G` у jail `web` в шаблоне — 512 МБ | Для nginx с TLS хватит; но в шаблоне web сейчас `LIMITS add memoryuse 512M` — при необходимости поднять |

## Шаги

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
- **`-Xmx3g` и `memoryuse 4G`** — на 8 ГБ ноды JVM, PostgreSQL и ZFS ARC
  должны уместиться; см. «Ресурсы» в плане аналитики.

#### Шаг 3. Связь между jail'ами: правило PF не понадобилось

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

Подробный разбор — в [`04-vnet-jail.md`](./04-vnet-jail.md) →
«Про `net.link.bridge.pfil_*`».

#### Шаг 4. Что требует проверки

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

#### Шаг 5. Доступ снаружи — reverse-proxy через jail `nginx` (выполнен 2026-11-30)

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

### 4. Отчёты

Вынесено в отдельный файл — [`08-metabase-reports.md`](./08-metabase-reports.md):
базовая настройка Metabase, роль для чтения и подключение к БД «Хлебушек»,
инструкция по сборке девяти вопросов и дашборда, сверка с прямым SQL,
ограничения и чек-лист Дня 8.

---

## Грабли

- Кириллица в X.509 требует `-utf8`, DNS-имена в `subjectAltName` — только ASCII
  или Punycode (разбор — в 1.8).
- `pg_hba.conf` разрешает из подсети jail'ов только пару «база `metabase` +
  пользователь `metabase`»; для `hlebushki` и роли `metabase_ro` нужна своя
  строка — см. [`08-metabase-reports.md`](./08-metabase-reports.md).
- Reverse-proxy обязан передавать `X-Forwarded-Proto` и `X-Forwarded-Host`, иначе
  редиректы Metabase уводят на `:3000` в обход nginx.

## Артефакты

- [`templates/metabase/Bastillefile`](./templates/metabase/Bastillefile),
  [`templates/metabase/metabase.conf`](./templates/metabase/metabase.conf) — шаблон jail'а и конфигурация приложения
- [`templates/web/nginx.conf`](./templates/web/nginx.conf) — reverse-proxy с TLS

## Приёмка (тестирование)

- [x] Jail `metabase` поднят шаблоном, Metabase отвечает
- [x] Связка `metabase → pg:5432` работает без правил PF
- [x] Снаружи Metabase открывается по HTTPS через reverse-proxy
- [x] Метабаза Metabase лежит в нашей БД, а не во встроенной H2
- [ ] Полный чек-лист Дня 8 — в [`08-metabase-reports.md`](./08-metabase-reports.md) → «Приёмка (тестирование)»
