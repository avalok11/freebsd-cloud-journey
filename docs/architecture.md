# Архитектура FreeBSD Private Cloud

Целевая архитектура продуктового кластера. Диаграмма в формате Mermaid — GitHub рисует её автоматически.

> **Что это за документ.** Верхнеуровневая карта проекта: что за стенд, какие
> ноды и jail'ы, какие ключевые решения приняты и **где искать детали**. Деталей
> здесь намеренно нет — только состояние, связи и ссылки.
>
> **Правило: документ всегда актуален.** Любое изменение стенда, схемы данных,
> jail'ов или принятых решений отражается здесь **в том же коммите**, что и само
> изменение. Документ — точка входа в проект: по нему должно быть можно
> восстановить всю картину, не читая отчёты по фазам.
>
> Второй такой же навигационный документ — [`roadmap.md`](./roadmap.md) (план по
> фазам и дням). Правило актуальности распространяется на оба.

## Навигация по репозиторию

| Что нужно | Куда смотреть |
|---|---|
| План по фазам, статус, что дальше | [`roadmap.md`](./roadmap.md) |
| Текущая архитектура, ноды, jail'ы, сеть, БД | этот документ |
| Конфиги нод «как применено» | [`../config/`](../config/) — по ноде, с README о расхождениях |
| Отчёты по фазам (реальный вывод, грабли) | [`phase-1/phase-1-zfs-report.md`](./phase-1/phase-1-zfs-report.md), [`phase-2/phase-2-report.md`](./phase-2/phase-2-report.md) |
| План текущей Фазы 2 по дням | [`phase-2/README.md`](./phase-2/README.md) |
| План аналитики (архитектура, схема БД, витрины, генератор) | [`phase-2/10-analytics-plan.md`](./phase-2/10-analytics-plan.md) |
| День 7: настройка Metabase, подключение к БД, сборка отчётов | [`phase-2/11-metabase-reports.md`](./phase-2/11-metabase-reports.md) |
| Чек-лист приёмки Дней 5–7: команды и ожидаемые результаты | [`phase-2/12-acceptance-checklist.md`](./phase-2/12-acceptance-checklist.md) |
| Код Дня 6: DDL, генератор, меню, загрузчик | [`phase-2/scripts/`](./phase-2/scripts/) |
| Runbook Дня 3 (jail с VNET, PF, откат) | [`phase-2/day3-vnet-runbook.md`](./phase-2/day3-vnet-runbook.md) |
| Теория: PF, VNET, Bastille, ZFS, bhyve | [`phase-1/`](./phase-1/), [`phase-2/01-jails-vs-containers.md`](./phase-2/01-jails-vs-containers.md) … [`phase-2/04-zfs-and-jails.md`](./phase-2/04-zfs-and-jails.md) |
| Правила для агентов в этом репозитории | [`../AGENTS.md`](../AGENTS.md) |

## Состояние на 2026-12-06

| Фаза | Статус |
|---|---|
| 0 — подготовка стенда | закрыта |
| 0.1 — SSH CA | закрыта |
| 1 — сеть, ZFS, сервисный SSH | закрыта |
| **2 — jails, bhyve, Bastille, аналитика** | **в работе: Дни 0–6 выполнены и приняты (2026-12-06), День 7 в работе — Metabase** |
| 3 — резервирование и HA | не начата (нужны 2+ VPS, Selectel в дефиците ресурсов) |

## Текущая фактическая топология (после 2026-10-27)

> **Изменение 2026-10-27.** Мастер-нода `fbsd-1-sel` выбыла: Selectel не может
> её запустить — не хватает ресурсов после массовой миграции компаний в дата-центр.
> Взамен поднимается `fbsd-3-sel`, которая занимает роль master'а. `fbsd-ca-sel` и
> `fbsd-2-sel` продолжают работать. Подробно — в
> [`phase-2/00-fbsd-3-sel-provisioning.md`](./phase-2/00-fbsd-3-sel-provisioning.md).

```mermaid
graph TB
    subgraph Laptop["Mac M4 — рабочая станция админа"]
        Console["Ansible-консоль<br/>ssh-keys + сертификаты<br/>~/.ssh/freebsd_lab"]
        GH["freebsd-cloud-journey<br/>GitHub, публичный<br/>github.com/avalok11/..."]
    end

    subgraph Selectel["Selectel VPS, регион Москва (≤10 000 ₽/мес)"]
        F3["<b>fbsd-3-sel</b><br/>FreeBSD 15.1 amd64<br/>публичный IP, внутренний 172.16.0.5<br/>4 vCPU, 8 ГБ RAM<br/><b>master: ZFS, реплика, jails, bhyve</b><br/>sshguard + TOTP + CA ✓"]
        CA["<b>fbsd-ca-sel</b><br/>FreeBSD 15.1 amd64<br/>мини-CA<br/>только sshd<br/>User CA + Host CA ✓"]
        F2["<b>fbsd-2-sel</b><br/>FreeBSD 15.1 amd64<br/>только внутренний 172.16.0.4<br/>jump-host через F3<br/>ZFS-реплика ✓"]
        F1["fbsd-1-sel<br/><b>выбыла</b><br/>не запускается:<br/>нет ресурсов в Selectel"]
        L1["deb-1-sel<br/>linux<br/>(планируется)"]
        Gitea["fbsd-4-sel<br/>gitea<br/>(планируется)"]
    end

    subgraph LocalLab["UTM локально на M4"]
        FARM["<b>fbsd-arm</b><br/>FreeBSD 15.1 arm64<br/>192.168.64.2<br/>sshguard + TOTP ✓<br/>host-ключ подписан ✓"]
        DARM["<b>deb-arm</b><br/>Debian 13.6 arm64<br/>192.168.64.4<br/>сравнение"]
    end

    Console -->|"ssh + TOTP + сертификат CA"| F3
    Console -->|"ssh + сертификат"| CA
    Console -->|"ssh -J fbsd-3-sel + сертификат"| F2
    Console -->|"ssh по ключу"| FARM
    Console -->|"ssh по ключу"| DARM
    Console -->|"git push"| GH
    CA -. "подписывает user-ключи" .-> Console
    CA -. "подписывает ключ репликации zfs_repl" .-> F3
    CA -. "подписывает host-ключи" .-> F3
    CA -. "подписывает host-ключи" .-> F2
    CA -. "подписывает host-ключи" .-> FARM
    F3 -. "ZFS replication по 172.16.0.0/16" .-> F2
    F3 -. "будет CARP" .-> F2
    F2 -. "ZFS replication" .-> L1
    Gitea -. "хранит" .-> InfraCfg["infra-configs<br/>приватный репо"]
```

### Роли нод на весь курс

| Нода | Роль | Фазы | Состояние |
|---|---|---|---|
| `fbsd-ca-sel` | SSH CA: подпись ключей, CRL | 0.1 → 8 | работает |
| `fbsd-3-sel` | **master**: ZFS-пул, источник репликации, jails, Bastille, bhyve; позже HA-мастер, Gitea, мониторинг | 1.5 → 8 | работает с 2026-10-27 |
| `fbsd-2-sel` | реплика ZFS; jump-only к `fbsd-3-sel`; позже HA-бэкенд | 1 → 8 | работает |
| `fbsd-arm` | arm64-лаборатория: jails, PF, ZFS, Bastille, сравнение с amd64 | 0 → 8 | локально, работает |
| `deb-arm` | Linux-мост | 0 → 8 | локально, работает |
| `fbsd-1-sel` | **выбыла**; при возвращении — ре-сид с master'а либо второй HA-узел | — | не запускается |

### Если `fbsd-1-sel` вернётся

| Сценарий | Как использовать |
|---|---|
| **Ре-сид (рекомендуется)** | Наполнить данными с master'а через `zfs send`/`zfs receive` — второй практический кейс DR почти бесплатно |
| **Второй HA-узел** | Пара `fbsd-3-sel` + `fbsd-1-sel` для CARP в Фазе 3; с тремя нодами можно проверить split-brain |
| **Снести** | Освободить деньги, если ресурсы в Selectel дорогие |

## Принципы

1. **Ноутбук — не часть кластера.** Это рабочая станция админа, через которую идёт управление.
2. **Динамический домашний IP — не проблема.** Все подключения инициируются от ноутбука к Selectel, обратного трафика нет.
3. **Два репозитория:**
   - `freebsd-cloud-journey` (GitHub, публичный) — кейс, отчёты, схемы, портфолио.
   - `infra-configs` (Gitea, приватный) — Ansible, конфиги, secrets. **Никаких реальных IP, доменов, сертификатов в публичном репо.**
4. **Локально — для экспериментов.** На M4 в UTM поднимаем FreeBSD arm64 для отладки, можно ломать без боли.
5. **Удалённо — production-like.** В Selectel FreeBSD amd64, как у реального заказчика.
6. **Межсервисный трафик — по приватной сети Selectel.** Репликация ZFS, сервисный SSH `zfs-repl`, будущий CARP/heartbeat — всё через `172.16.0.0/16`, не через интернет. Дешевле, быстрее, меньше поверхность атаки.

## Что развёрнуто (фактически)

### Selectel

| Нода | Хостнейм | ОС | Внешний IP | Внутренний IP | Назначение | Статус |
|---|---|---|---|---|---|---|
| **fbsd-1-sel** | `fbsd-1-sel.lab.sel` | FreeBSD 15.1-RELEASE amd64 | `178.72.xxx.xxx` (замазан) | `172.16.0.2/16` (vtnet0) | Бывший master, jump-host | **не запускается** — Selectel не хватает ресурсов (с 2026-10-27) |
| **fbsd-ca-sel** | `fbsd-ca-sel.lab.sel` | FreeBSD 15.1-RELEASE amd64 | `178.72.xxx.xxx` (замазан) | `172.16.0.3/16` (vtnet0) | Мини-CA, только sshd | **активен**, User CA + Host CA, CRL, вход с Mac M4 напрямую |
| **fbsd-2-sel** | `fbsd-2-sel.lab.sel` | FreeBSD 15.1-RELEASE amd64 | **нет** (только приватный) | `172.16.0.4/16` (vtnet0) | ZFS-реплика, будущая CARP-пара | **активен**, sshguard + CA-доверие, вход через `ssh -J fbsd-3-sel` (TOTP снят 2026-09-06, см. раздел «Безопасность на `fbsd-2-sel`» ниже) |
| **fbsd-3-sel** | `fbsd-3-sel.lab.sel` | FreeBSD 15.1-RELEASE amd64 | `178.72.xxx.xxx` (замазан) | `172.16.0.5/16` (vtnet0) | **master**: ZFS-пул, источник репликации, jails, Bastille, bhyve; jump-host к `fbsd-2-sel` | **активен** с 2026-10-27, **8 ГБ RAM / 4 vCPU** (апгрейд 2026-11-28), sshguard + TOTP + CA-доверие; конфиги в [`config/fbsd-3-sel/`](../config/fbsd-3-sel/) |

### Локальный стенд (UTM на Mac M4)

| ВМ | Хостнейм | ОС | IP | Назначение | Статус |
|---|---|---|---|---|---|
| **fbsd-arm** | `fbsd-arm` | FreeBSD 15.1 arm64 | `192.168.64.2` | Эксперименты | **активен**, sshguard + TOTP, host-ключ подписан |
| **deb-arm** | `deb-arm` | Debian 13.6 arm64 | `192.168.64.4` | Сравнение с Linux | **активен**, ssh по ключу |

## Сеть

| Сеть | Назначение | CIDR |
|---|---|---|
| **Публичная** (Selectel) | Доступ из интернета, ssh, http | Выдаётся Selectel |
| **Приватная Selectel** | Связь между нодами внутри дата-центра | `172.16.0.0/16` (по умолчанию) |
| **Host-Only UTM** (локально) | Связь Mac M4 ↔ локальные ВМ | `192.168.64.0/24` |
| **CARP / внутренняя** (планируется) | Связь между FreeBSD-нодами для HA | `10.10.0.0/24` |
| **Storage** (планируется) | ZFS-репликация | `10.10.1.0/24` |
| **Bastille VNET** | Сеть для jail-ов на `fbsd-3-sel`, шлюз `10.10.10.1` на мосте | `10.10.10.0/24` |

### Jail'ы на `fbsd-3-sel` (Bastille, VNET)

| Jail | IP | Что внутри | Статус |
|---|---|---|---|
| `web` | `10.10.10.10` | nginx на 443 (TLS) → reverse-proxy на `metabase:3000`; наружу через `rdr 443` | работает (День 3 + День 5) |
| `pg` | `10.10.10.20` | PostgreSQL 17, БД «Хлебушек» + метабаза Metabase | работает (День 5); данные загружены, витрины собраны (День 6) |
| `metabase` | `10.10.10.21` | Metabase на 3000, своя метабаза — в БД `pg` | работает, страница настройки открывается по HTTPS |

Все jail'ы — VNET: свой сетевой стек, свой `lo0`, выход наружу только через NAT
хоста (`nat on vtnet0 from 10.10.10.0/24`). Подробности сети — в
[`phase-2/03-vnet-and-network.md`](./phase-2/03-vnet-and-network.md).

**Важное свойство, установленное на Дне 5:** jail'ы в одном мосте видят друг
друга **напрямую по L2, мимо PF**. Трафик между ними не маршрутизируется хостом
и не попадает под inet-правила. Поэтому «изоляции jail→jail» в нашем ruleset'е
нет — она была декларацией. Настоящая изоляция потребовала бы разных мостов и
подсетей; на стенде принята плоская L2-модель, а доступ к PostgreSQL ограничен
`pg_hba.conf` (подсеть jail'ов + `scram-sha-256`) и паролем.

### TLS и доступ снаружи

| Слой | Что | Где |
|---|---|---|
| TLS-CA | отдельный **X.509 CA** (наш SSH-CA из Фазы 0.1 для TLS непригоден) | `fbsd-ca-sel`, `/usr/local/tlsca/` |
| Сертификат | `hlebushki.lab.sel`, SAN: DNS + публичный IP ноды | на ноде, в jail `web` |
| Reverse-proxy | nginx в jail `web` на 443 → `proxy_pass http://10.10.10.21:3000` | [`phase-2/templates/web/nginx.conf`](./phase-2/templates/web/nginx.conf) |
| PF | `rdr on vtnet0 proto tcp to port 443 -> 10.10.10.10 port 443` | `config/fbsd-3-sel/etc/pf.conf` |
| Клиент | публичный IP ноды в `/etc/hosts` на Mac, корень CA — в macOS Keychain | — |

**Два ограничения, которые надо помнить:** кириллица в сертификате требует
`-utf8` (иначе читается как Latin-1), а DNS-имена в `subjectAltName` — только
ASCII или Punycode. Разбор — в [`phase-2/README.md`](./phase-2/README.md) →
«Грабли и открытия».

## Аналитический контур: БД «Хлебушек»

Учебная аналитическая система поверх сети пекарен. **Бренд вымышленный** —
синтетические данные не должны выглядеть как отчётность реальной компании.
Скидок и бонусов в модели нет, кассиры вымышленные, персональных данных нет.

**Звёздная модель:** 8 справочников вокруг трёх таблиц фактов.

```mermaid
erDiagram
    dim_cluster  ||--o{ dim_store   : "куст объединяет точки"
    dim_store    ||--o{ dim_cashier : "сотрудники точки"
    dim_position ||--o{ dim_cashier : "должность"
    dim_category ||--o{ dim_product  : "товар в категории"
    dim_store    ||--o{ fact_sale    : "продажи в точке"
    dim_cashier  ||--o{ fact_sale    : "кассир обслужил чек"
    fact_sale    ||--o{ fact_sale_item : "позиции чека"
    dim_product  ||--o{ fact_sale_item : "товар в позиции"
    fact_sale    ||--o{ fact_payment   : "оплаты чека"
```

| Слой | Что | Ключевое решение |
|---|---|---|
| Справочники | `dim_cluster`, `dim_store`, `dim_position`, `dim_cashier`, `dim_category`, `dim_product`, `dim_date`, `dim_time` | `dim_store`, `dim_cashier`, `dim_product` — **SCD Type 2**: версии с `valid_from` / `valid_to` / `is_current` / `status`, факты ссылаются на **id версии на дату факта** |
| Факты | `fact_sale`, `fact_sale_item`, `fact_payment` | `date_id` и `hour` хранятся рядом с `ts` — на выражение `ts::date` FK не повесить |
| Витрины | `mv_sales_daily`, `mv_sales_period` (с дельтой год-к-году внутри), `mv_basket`, `mv_basket_mix`, `mv_product_popularity`, `mv_cashier_rating` | агрегация по **бизнес-ключу** (`store_code`, `cashier_code`, `product_sku`), а не по id версии — иначе сравнение год-к-году не соединяется |
| Представления | `v_yoy_day`, `v_yoy_dow`, `v_yoy_week`, `v_yoy_month` | готовые колонки `revenue_prev` / `revenue_delta_pct` — в Metabase без подзапросов |

**Объём данных** (генератор, seed `20260301`): 654 612 чеков, 1 895 412 позиций,
738 761 платёж, 134 МБ CSV, ~7 секунд генерации. 15 версий точек, 51 версия
кассиров, 106 версий товаров. Цифры — строки данных; в CSV на строку больше
(заголовок).

События, которые генерируются для демонстрации SCD2: ремонт `ST-03` и реновация
`ST-07`, закрытие `ST-06` по штрафам с 2026-05-15, повышения и переводы
кассиров, увольнения, повышение цен на 12 % с 2026-05-01, вывод позиции
`CLD-AMT-075` из ассортимента.

Детали — в [`phase-2/10-analytics-plan.md`](./phase-2/10-analytics-plan.md)
(разделы 2–3) и [`phase-2/scripts/`](./phase-2/scripts/) (DDL, генератор,
меню, загрузчик).

## Ключевые решения (верхний уровень)

| Решение | Почему | Детали |
|---|---|---|
| `fbsd-3-sel` — **дополнение** к стенду, а не замена `fbsd-1-sel` | адреса не переиспользуются, данные восстанавливаются с собственной реплики | [`phase-2/00-fbsd-3-sel-provisioning.md`](./phase-2/00-fbsd-3-sel-provisioning.md) |
| Bastille, ZFS-датасет `tank/jails` отдельным префиксом | двойное «jails» в пути — осознанный размен: Bastille не работает с `zroot/tank`, где наши данные | [`phase-2/02-bastille-vs-others.md`](./phase-2/02-bastille-vs-others.md) |
| Мост jail'ов **без** физического интерфейса, шлюз `10.10.10.1` на мосте | FreeBSD 15 запрещает адрес на члене моста; у `vtnet0` единственный адрес ноды; трафик через мост минул бы PF | [`phase-2/03-vnet-and-network.md`](./phase-2/03-vnet-and-network.md) |
| NAT по **подсети**, а не по таблице `<jails>` | Bastille наполняет `<jails>` только для jail'ов без VNET | [`phase-2/03-vnet-and-network.md`](./phase-2/03-vnet-and-network.md) |
| Плоская L2-модель между jail'ами | изоляции jail→jail в одном мосте не существует; связка БД↔BI нужна, разные мосты — лишняя сложность | [`phase-2/03-vnet-and-network.md`](./phase-2/03-vnet-and-network.md) |
| Метабаза Metabase — **в нашей БД**, не во встроенной H2 | снапшот jail'а `pg` = снапшот дашбордов и вопросов | [`phase-2/10-analytics-plan.md`](./phase-2/10-analytics-plan.md) |
| Бренд данных вымышленный («Хлебушек»), скидок и бонусов нет | синтетика не должна выглядеть как отчётность реальной сети; что не моделируем — не заводим в схему | [`phase-2/10-analytics-plan.md`](./phase-2/10-analytics-plan.md) |
| Секреты, ключи и **публичные IP** в репозитории не хранятся | публичный репозиторий; в командах — плейсхолдеры, в конфигах — только внутренние адреса | [`../config/README.md`](../config/README.md) |
| Доступ к Metabase — nginx с TLS, а не публикация 3000 | HTTPS, единая точка входа, порт 3000 наружу не открывается | [`phase-2/10-analytics-plan.md`](./phase-2/10-analytics-plan.md) → 1.8 |

## Известные незакрытые вопросы

| Что | Статус |
|---|---|
| Корень CA в Keychain на Маке | сертификаты перевыпущены с `-utf8` 2026-12-06 (в jail `web`: `subject=CN=hlebushki.lab.sel, O=Хлебушек`, `issuer=CN=Хлебушек Lab TLS CA`). Осталось заменить корень в Keychain: удалить старый, добавить новый `tlsca.crt` — см. [`phase-2/10-analytics-plan.md`](./phase-2/10-analytics-plan.md) → 1.8, шаг 2 |
| `pg_hba.conf` | из подсети jail'ов разрешена только пара «база `metabase` + пользователь `metabase`». Для `hlebushki` и роли `metabase_ro` нужна своя строка — см. [`phase-2/11-metabase-reports.md`](./phase-2/11-metabase-reports.md) |
| Шаблон `metabase` на ноде | в `/usr/local/bastille/templates/metabase/metabase.conf` нет `JAVA_OPTS`, хотя в jail'е `/usr/local/etc/metabase.conf` он есть (строка 7) — синхронизировать шаблон на ноде с репозиторием |
| `fbsd-1-sel` | выбыла; при возвращении — ре-сид с master'а либо второй HA-узел |

Закрыто по выводу команд с ноды. 2026-12-05: `defaultrouter` в jail `web` равен
`10.10.10.1`; данные Дня 6 загружены полностью, все шесть витрин и четыре
представления пересобраны. 2026-12-06: jail `web2` остановлен и уничтожен;
системный `/usr/bin/curl` отвечает `200 OK` — ошибка `SSL certificate problem`
была у `curl` из conda-окружения, он не смотрит Keychain; `JAVA_OPTS="-Xmx3g"`
в конфиге jail'а присутствует; `pf.conf` в репозитории синхронизирован с нодой
(публикуется только 443, правила для 80 закомментированы).


## Безопасность на FreeBSD-нодах (fbsd-ca-sel, fbsd-arm, fbsd-3-sel)

- ✅ SSH по ключу (ed25519, `~/.ssh/freebsd_lab` на Mac M4).
- ✅ TOTP через Yandex Key (`pam_google_authenticator`).
- ✅ `PasswordAuthentication no`, `PermitRootLogin no`.
- ✅ AuthenticationMethods: `publickey,keyboard-interactive:pam`.
- ✅ sshguard + PF (активирован, таблица `<sshguard>`, тест блокировки пройден).
- ✅ ntpd для синхронизации времени.
- ✅ NTP-сервер time.cloudflare.com.
- ✅ **SSH CA (Фаза 0.1 закрыта):** User CA + Host CA на `fbsd-ca-sel`. Host-ключи `fbsd-2-sel`, `fbsd-3-sel`, `fbsd-arm` подписаны (TTL 52w); `fbsd-1-sel` выбыла. Пользовательский ключ `freebsd_lab` подписан (TTL 8h, переподпись). CRL настроен вручную, проверен. **Автоматизация CRL — Фаза 4** (Ansible).

## Безопасность на `fbsd-2-sel` (jump-only, без TOTP)

- ✅ SSH по сертификату (User CA + Host CA, вход под `avalok11` по `freebsd_lab-cert.pub`).
- ✅ `PasswordAuthentication no`, `PermitRootLogin no`.
- ✅ AuthenticationMethods: `publickey` (без `keyboard-interactive`).
- ✅ sshguard + PF.
- ✅ ntpd синхронизирован.
- ✅ `user_ca.pub` скопирован на `fbsd-2-sel`, `TrustedUserCAKeys` в `sshd_config`, sshd рестартован — вход по user-сертификату работает.
- ✅ Баннер доделан (через `/etc/motd` и `Banner /etc/issue.net` в `sshd_config`).

**Почему без TOTP:** `fbsd-2-sel` не имеет публичного IP, зайти можно только через `fbsd-3-sel` (jump-host), на котором TOTP уже стоит. Двойной TOTP на цепочке — избыточен и замедляет работу. Единственная защита ноды — пара ed25519-ключ + сертификат CA с TTL 8h, что сознательно принято как tradeoff (см. «Ключевые решения» в `docs/phase-1/README.md`).

## Хранилище (ZFS-пулы) — в работе

| Нода | Пул | Назначение | RAID |
|---|---|---|---|
| fbsd-3-sel | zroot + tank | **master**: система + данные + jails | stripe на Selectel (1 диск); mirror в проде |
| fbsd-2-sel | zroot + tank | Система + приёмник реплики (`zroot/tank/repl`) | stripe на Selectel |
| fbsd-1-sel | — | выбыла, диск недоступен | — |
| deb-1-sel | tank | Бэкапы, offsite-реплики | mirror (планируется) |

## Сервисы в jail'ах: что дальше

Фактические jail'ы и их статус — в разделе «Jail'ы на `fbsd-3-sel`» выше. Эти
сервисы ещё **не подняты**, они идут по плану:

| Jail | Сервис | Порт | Когда |
|---|---|---|---|
| `app` | PHP-FPM / приложение | 9000 (internal) | Фаза 2, День 12 — финальный шаблон |
| `mail` | Postfix + Dovecot | 25, 143, 587 | Фаза 4+ |
| `monitor` | Prometheus + Grafana | 9090, 3000 | Фаза 5 |
| `gitea` | Gitea (приватный `infra-configs`) | 3000 | Фаза 4 |

План по дням текущей фазы — [`phase-2/README.md`](./phase-2/README.md),
расписание по фазам — [`roadmap.md`](./roadmap.md).

## История изменений

- **2026-11-28 (v3.6)** — `fbsd-3-sel` расширена до 4 vCPU / 8 ГБ RAM: снимается риск нехватки памяти под связку «PostgreSQL + Metabase» в jail'ах и под bhyve с Debian. В Фазе 2 аналитика перенесена на Дни 5–7 (сразу после Bastillefile) — задача срочная, а зависимостей от более поздних дней у неё нет. Меню и данные — по вымышленной сети «Хлебушек», скидок и бонусов в модели нет.
- **2026-10-27 (v3.5, unplanned: появился fbsd-3-sel)** — мастер-нода `fbsd-1-sel` перестала запускаться: Selectel не может её поднять, не хватает ресурсов после массовой миграции компаний в дата-центр. `fbsd-ca-sel` и `fbsd-2-sel` работают — вероятно, они на другом физическом сервере. Развёрнута `fbsd-3-sel`: FreeBSD 15.1 amd64, 4 ГБ RAM, приватный адрес **`172.16.0.5`**, 40 ГБ SSD, публичный IP.

  `fbsd-3-sel` — **дополнение** к стенду, а не замена `fbsd-1-sel`: адреса не переиспользуются, `172.16.0.2` остаётся за выбывшей нодой. Отсюда `from="172.16.0.2"` в principals-файле на реплике надо менять на `172.16.0.5` — и держать **одного** источника репликации, а не оба адреса сразу (два master'а на одну реплику = расхождение цепочки инкрементов).

  Три следствия, которые пришлось разобрать:
  1. **`fbsd-2-sel` застряла** — её единственный путь входа шёл через `fbsd-1-sel` как jump-host. Новая нода первым делом становится jump-host'ом, реплика снова доступна.
  2. **Данные восстанавливаются с собственной реплики** — `zfs send -R` с `fbsd-2-sel` → `zfs receive` на `fbsd-3-sel`. Механизм Фазы 1 впервые сработал по назначению: это реальный DR-сценарий, а не упражнение.
  3. **Приватный ключ `zfs_repl` уцелел** — он был в бэкапе (KeePassXC), поэтому на новый master'е просто переиспользован, без ротации и без отзыва. Первая задуманная ротация ключа и первый отзыв сертификата в курсе из-за этого **не состоялись** — процедура осталась в плане как регламент на случай реальной утечки.

  Плюс найденная при разборе конфигов проблема: `nullok` в `/etc/pam.d/sshd` вместе с `sufficient` вырождает второй фактор в формальность для пользователей без TOTP. Подробно — в [`config/fbsd-3-sel/README.md`](../config/fbsd-3-sel/README.md).

  План: [`phase-2/00-fbsd-3-sel-provisioning.md`](./phase-2/00-fbsd-3-sel-provisioning.md). Роли нод на весь курс пересмотрены: `fbsd-3-sel` — master (ZFS, репликация, jails, bhyve, позже HA-мастер и Gitea), `fbsd-2-sel` — реплика и HA-бэкенд, `fbsd-ca-sel` — CA. `fbsd-1-sel`, если вернётся, — ре-сид с master'а либо третья нода HA-пары.

- **2026-10-26 (v3.4, Фаза 1 закрыта)** — Неделя 3 завершена: репликация `fbsd-1-sel → fbsd-2-sel` работает end-to-end (полная отправка + инкременты), сервисная учётка `zfs-repl` ограничена `AuthorizedPrincipalsFile` + `zfs allow` без sudo, failover проверен: при выключенном master реплика читается и пишется, после возврата ноды цепочка инкрементов не рвётся. Пункт «сравнение с Linux (ext4+LVM, btrfs) на deb-arm» пропущен по решению и перенесён в Фазу 7. Начинается Фаза 2 (jails, bhyve, Bastille).
- **2026-10-12 (v3.3, по итогам ревизии Дня 3 Фазы 1)** — исправлены фактические ошибки в документации: `fbsd-ca-sel` имеет публичный IP и принимает вход с Mac M4 напрямую (было «jump через F1» — противоречило roadmap и phase-0.1); приватный ключ репликации `zfs_repl` перенесён со схемы ноутбука на `fbsd-1-sel`, где он и живёт (`from="172.16.0.2"` не пускает подключения с ноутбука). Репликация по-прежнему `fbsd-1-sel → fbsd-2-sel` по `172.16.0.0/16`.
- **2026-09-06 (v3.2, Неделя 1 Фазы 1 закрыта)** — `fbsd-2-sel` приведён к финальному виду: TOTP снят, `user_ca.pub` скопирован, `TrustedUserCAKeys` в `sshd_config` + рестарт, баннер в `/etc/motd` + `Banner` в `sshd_config`. Все пункты «Что нужно донастроить» закрыты, раздел удалён. Сеть унифицирована с `fbsd-1-sel` (search domain `lab.sel`, CIDR-нотация, полный DNS-список). PF v2 (antispoof, NAT-stub) применён на обеих нодах через единый `docs/phase-1/pf-ruleset.conf`. Неделя 1 (Сеть + PF) — полностью закрыта.
- **2026-09-06 (v3.1, День 1 Фазы 1, продолжение)** — на `fbsd-2-sel` снят TOTP (jump-only, single factor: ed25519 + сертификат). `user_ca.pub` скопирован на ноду, `TrustedUserCAKeys` — в работе. Причина: `fbsd-2-sel` без публичного IP, единственный путь входа — через `fbsd-1-sel` (где TOTP уже стоит), двойной TOTP на цепочке избыточен.
- **2026-08-30 (v3, День 1 Фазы 1)** — поднят `fbsd-2-sel` в Selectel (FreeBSD 15.1 amd64, только приватный IP `172.16.0.4`, jump-host через `fbsd-1-sel`). Базовый харденинг + sshguard + TOTP + ntpd выполнены. Host-ключ подписан через `fbsd-ca-sel` (TTL 52w). Баннер и User CA-доверие (`TrustedUserCAKeys`) — в работе. Решение: `fbsd-2-sel` остаётся без публичного IP, межсервисный трафик идёт по `172.16.0.0/16`.
- **2026-08-28 (v2.3, Фаза 0.1 закрыта)** — User CA + Host CA на `fbsd-ca-sel`, подписаны host-ключи `fbsd-1-sel` и `fbsd-arm`, CRL настроен, TTL-тест пройден.
- **2026-08-11 (v2.1)** — на fbsd-1-sel активирован sshguard + PF, статус синхронизирован с fbsd-arm.
- **2026-08-11 (v2)** — развёрнут `fbsd-1-sel` в Selectel (FreeBSD 15.1, публичный IP, ssh + TOTP), `deb-arm` в UTM (Debian 13.6). Фактические IP зафиксированы.
- **2026-08-06 (v1)** — стартовая схема, добавлены два репозитория (GitHub + Gitea), гибридный стенд.
