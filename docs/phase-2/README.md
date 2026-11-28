# Фаза 2 — Виртуализация и изоляция: jails, bhyve, Bastille

**Статус:** не начата
**Период:** ноябрь 2026 — январь 2027 (планируется)
**Цель фазы:** научиться разворачивать изолированные сервисы, шаблонизировать их, клонировать, и получить честное сравнение «jail против полноценной виртуализации» на одинаковом железе.

> **Как читать файлы фазы.** Этот README — уровень фазы: что делаем, зачем, какие решения
> приняли. Механика Bastille, команды и реальный вывод терминала — в отчёте фазы
> (`phase-2-report.md`, появится по ходу). Детали сюда не дублируются.

## Изменение с 2026-10-27: выбыл fbsd-1-sel, появился fbsd-3-sel

Мастер-нода `fbsd-1-sel` перестала запускаться — в Selectel не хватает ресурсов
после массовой миграции компаний в дата-центр. `fbsd-ca-sel` и `fbsd-2-sel`
работают. Чтобы продолжить курс, разворачивается новая нода **`fbsd-3-sel`**,
которая занимает роль master'а.

Это unplanned-работа, но она даёт то, чего нет ни в одном учебном курсе:
**реальное восстановление master'а с собственной реплики** — механизм, который мы
построили в Фазе 1, впервые сработал по назначению.

Подробный план: [`00-fbsd-3-sel-provisioning.md`](./00-fbsd-3-sel-provisioning.md) —
Дни 0–1, роли нод на весь курс, сценарий возвращения `fbsd-1-sel` и фолбэк, если
Selectel не даст новый VPS.

### Роли нод на весь курс

| Нода | Роль | Фазы |
|---|---|---|
| `fbsd-ca-sel` | SSH CA: подпись ключей, CRL | 0.1 → 8 |
| `fbsd-3-sel` | **master**: ZFS-пул, источник репликации, jails, Bastille, bhyve; позже HA-мастер, Gitea, мониторинг | 1.5 → 8 |
| `fbsd-2-sel` | реплика ZFS, jump-only к `fbsd-3-sel`; позже HA-бэкенд | 1 → 8 |
| `fbsd-arm` (локально) | arm64-лаборатория: jails, PF, ZFS, Bastille, сравнение с amd64 | 0 → 8 |
| `deb-arm` (локально) | Linux-мост | 0 → 8 |
| `fbsd-1-sel` | **выбыла**; при возвращении — ре-сид либо второй HA-узел | — |

## Входные данные из Фазы 1

Фаза 2 начинается не с нуля — часть инфраструктуры уже подготовлена:

| Что | Где | Зачем в Фазе 2 |
|---|---|---|
| `zroot/tank/jails` — датасет под jails | `zroot/tank` на `fbsd-3-sel` | создаётся в День 1, jail'ы будут ZFS-датасетами → мгновенные snapshot/clone |
| NAT-заглушка под jails в PF ruleset | `docs/phase-1/pf-ruleset.conf` (закомментирован) | раскомментировать для VNET: jail'ы ходят в интернет через NAT |
| Unified ruleset v2 на всех нодах | `pf-ruleset.conf` | PF для VNET добавляется в тот же файл, а не отдельным |
| Сервисный SSH + CA | Фаза 0.1 + 1 | управление нодами, вход в jail'ы по ключу |
| **Реплика ZFS как механизм DR** | Фаза 1 | на `fbsd-3-sel` данные восстанавливаются с `fbsd-2-sel` |

## Что сделано

- [ ] Bastille: установка, конфигурация, bootstrap
- [ ] Первый jail (nginx) с VNET-сетью
- [ ] Bastillefile для типового веб-сервиса
- [ ] Snapshot/clone workflow на jail
- [ ] Переносимость arm64 ↔ amd64 (один Bastillefile на обеих архитектурах)
- [ ] Тесты изоляции
- [ ] bhyve с Debian (только amd64, в Selectel)
- [ ] Бенчмарк jail vs bhyve
- [ ] `bastille-automation.sh` — скрипт развёртывания сервиса

## Теоретические заметки

- [00-fbsd-3-sel-provisioning.md](./00-fbsd-3-sel-provisioning.md) — **развёртывание нового master'а и восстановление после потери fbsd-1-sel**: план Дней 0–1, роли нод на весь курс, сценарий возвращения, фолбэк
- [01-jails-vs-containers.md](./01-jails-vs-containers.md) — как устроена изоляция в ядре FreeBSD: `jail(2)`, что изолируется, а что нет, и сравнение с Docker/LXC
- [02-bastille-vs-others.md](./02-bastille-vs-others.md) — модель Bastille (release → jail → ZFS-датасет), типы jail'ов, Bastillefile, `bastille.conf`, pkgbase на 15.x, сравнение с iocage и pot
- [03-vnet-and-network.md](./03-vnet-and-network.md) — VNET: свой сетевой стек ядра, анатомия `bridge` + `epair`, NAT и `rdr` в PF, свой PF внутри jail'а
- [04-zfs-and-jails.md](./04-zfs-and-jails.md) — ZFS + jails: мгновенные снапшоты и клоны, делегирование датасетов через `zfs jail`, миграция jail'а тем же `zfs send/receive`, что и в Фазе 1

## План по неделям и дням (~6 ч/неделю)

### Неделя 1 — Новая нода, восстановление, Bastille
**Цель:** поднять `fbsd-3-sel`, вернуть стенду рабочее состояние, jail поднят и слушает HTTP.

> **Дни 0–1 закрыты 2026-10-30.** Нода развёрнута, данные восстановлены с
> реплики (`zroot/tank/data`, снапшоты `repl-1..repl-6`), сквозной цикл
> репликации работает. Подробности — в
> [`00-fbsd-3-sel-provisioning.md`](./00-fbsd-3-sel-provisioning.md) → «Результат Дня 1».

- **День 0 (~3 ч) — Развёртывание `fbsd-3-sel`**
  - VPS в Selectel: FreeBSD 15.1 amd64, 4 ГБ RAM / 40 ГБ SSD, публичный IP, приватный адрес **`172.16.0.5`** (*выполнено 2026-10-27*; **апгрейд 2026-11-28: 4 vCPU / 8 ГБ RAM**). Адрес не переиспользуется — `172.16.0.2` остаётся за выбывшей `fbsd-1-sel`, значит `from=` в principals-файле надо менять (День 1)
  - Установка, sshd, закрытый root, баннер
  - Hardening по Фазе 0: PF ruleset из репо, sshguard, TOTP
  - Host-сертификат через `fbsd-ca-sel`, Host CA в `known_hosts` на всех нодах
  - ZFS: `zroot` → `zroot/tank` → `logs`/`repl`/`secure` (**`data` не создаём** — его создаст приём потока)
  - Команды: [`00-fbsd-3-sel-provisioning.md`](./00-fbsd-3-sel-provisioning.md) → «День 0»

- **День 1 (~2 ч) — Восстановление данных и смена ключа**
  - `fbsd-3-sel` становится jump-host'ом к `fbsd-2-sel` — реплика снова доступна
  - Восстановление `zroot/tank/data` с реплики: `zfs send -R` с `fbsd-2-sel` → `zfs receive` на `fbsd-3-sel`. **Это DR-сценарий: master восстановлен с собственной реплики**
  - Новый сервисный ключ `zfs_repl`: сгенерировать, подписать на CA **в новом каталоге** (`zfs_repl_3` — иначе сертификат выйдет на старый ключ), **отозвать старый** через CRL (первый реальный отзыв в курсе)
  - `from=` в principals-файле на реплике — привести к новому IP master'а: `172.16.0.5`
  - Посеять маркер `/var/db/zfs-replication/last-snapshot` из фактического состояния реплики
  - Проверка сквозного цикла: `@repl-6` принят
  - Команды: [`00-fbsd-3-sel-provisioning.md`](./00-fbsd-3-sel-provisioning.md) → «День 1»

- **День 2 (~2 ч) — Bastille: установка и bootstrap**
  - `pkg install bastille` на `fbsd-3-sel` (актуальная версия — 1.4.4)
  - В `bastille.conf` выставить `bastille_zfs_enable="YES"`, `bastille_zfs_zpool="zroot"`, `bastille_zfs_prefix="tank/jails"`. `bastille_zfs_enable` по умолчанию `NO` — без него jail'ы не будут датасетами и не получат снапшотов
  - `bastille setup storage` и `bastille setup loopback`
  - **Bootstrap.** В FreeBSD 15 базовая система управляется через `pkgbase`, поэтому для тонких jail'ов:
    ```sh
    bastille bootstrap --pkgbase 15.1-RELEASE
    ```
    Классический `bastille bootstrap 15.1-RELEASE update` — workflow для jail'ов на FreeBSD 14.x. На 15.1 workflow другой, это надо учесть.
  - Проверка: `bastille list`, `zfs list zroot/tank/jails` — jail'ы должны лежать именно там, где мы сказали
  - **Артефакт:** вывод `bastille list` и `zfs list` в отчёте фазы

  > **Никогда не запускать голый `bastille setup` и `bastille setup firewall` на
  > `fbsd-3-sel`.** Проверено по исходникам Bastille 1.4.4: `configure_pf` на
  > существующем чужом `pf.conf` **вставляет свой блок в начало файла**, а в нём
  > `block in all`. Про SSH это **не** «обрубание»: в PF решает **последнее
  > совпавшее** правило («For `block` and `pass`, the last matching rule decides
  > what action is taken», `pf.conf(5)`, раздел PACKET FILTERING), поэтому наши
  > разрешения, стоящие ниже, catch-all перебьют и SSH продолжит работать.
  > Реальный вред в другом: `pass out quick keep state` из блока Bastille
  > окажется **выше** нашего ruleset'а и станет терминальным для исходящего
  > трафика, а `scrub`, NAT, `table <jails>`, `rdr-anchor` и `anchor "bastille/*"`
  > продублируются. Итог — наш ruleset молча превращается в гибрид, а файл в
  > репозитории перестаёт соответствовать ноде. Голый `bastille setup` вызывает
  > `configure_pf` наравне с остальными шагами, поэтому он опасен так же.
  > Anchor'ы Bastille (`table <jails>`, `nat from <jails>`, `rdr-anchor`,
  > `anchor "bastille/*"`, `set skip on lo`) добавляем в наш `pf-ruleset.conf`
  > сами — на Дне 3. Разбор — в
  > [`02-bastille-vs-others.md`](./02-bastille-vs-others.md).

- **День 3 (~2 ч) — Первый jail с VNET**
  - **Схема сети.** Jail'ы живут в `10.10.10.0/24` ([architecture.md](../architecture.md), сеть
    «Bastille VNET»). Мост `bridge0` — **только** для jail'ов: физического интерфейса внутри
    нет, на самом мосте шлюз jail'ов `10.10.10.1/24`. Трафик jail'а маршрутизирует хост
    (`net.inet.ip.forwarding=1`) и NAT'ится в `172.16.0.5`. Почему именно так —
    в [`03-vnet-and-network.md`](./03-vnet-and-network.md)
  - **Порядок действий**, каждый шаг — с проверкой:
    1. Снять фактическое состояние: `pfctl -si`, `pfctl -sr -v`, `cat /etc/pf.conf`,
       `bastille list releases`, `bastille version` — **сделано 2026-11-06, результат
       в [runbook'е](./day3-vnet-runbook.md) → «Результат съёмки»**
    2. `bastille setup vnet` — ставит `jib` и `/etc/devfs.rules` (`bastille_vnet=13`). PF не трогает.
       Плюс `sysrc bastille_network_gateway=10.10.10.1` — иначе Bastille возьмёт шлюз
       маршрута по умолчанию хоста
    3. Мост и форвардинг: `sysrc cloned_interfaces+=bridge0`,
       `sysrc ifconfig_bridge0="inet 10.10.10.1/24 up"`, `sysrc gateway_enable=YES`,
       `sysrc bastille_enable=YES` (иначе jail'ы не поднимутся при загрузке)
    4. PF: применить [`pf-ruleset-jails.conf`](./pf-ruleset-jails.conf) — сперва
       `sudo pfctl -nf /etc/pf.conf` (только проверка), затем `sudo pfctl -f /etc/pf.conf`
    5. `bastille create -B web 15.1-RELEASE 10.10.10.10/24 bridge0 --gateway 10.10.10.1`
       — имя релиза = **имя каталога** в `/usr/local/bastille/releases/`
       (`bastille create` проверяет каталог, а `bastille list releases` в 1.4.4
       печатает patch-level userland'а — `15.1-RELEASE-p6`, это другое)
    6. `bastille pkg web install nginx`, затем `bastille cmd web sysrc nginx_enable=YES`
       и `bastille cmd web service nginx start`
    7. Проверки: изнутри `bastille cmd web ping -c2 8.8.8.8`, с хоста
       `curl http://10.10.10.10/`, снаружи — через `rdr` в тот же `pf.conf`
  - **Артефакт:** конфиг VNET + вывод проверок
  - **Процедура:** [`day3-vnet-runbook.md`](./day3-vnet-runbook.md) — пошагово, с проверками
    на каждом шаге и откатом PF
  - **Прогресс (2026-11-06):** Шаг 0 (съёмка состояния ноды) — выполнен и зафиксирован в
    отчёте; Шаги 1–2 (`setup vnet`, мост `bridge0`, шлюз `10.10.10.1/24`, форвардинг) —
    выполнены на ноде, вывод зафиксирован в отчёте. Остались Шаги 3–6: применение
    ruleset v3.1, создание jail'а, nginx, проверки

  > **Важно.** В Bastille 1.4.4 у `bastille create` нет ни флага `--release`, ни синтаксиса
  > `bastille create web nginx` — сервисы описываются Bastillefile'ом (День 4). Пакеты ставятся
  > отдельно: `bastille pkg web install nginx`. И `bastille rdr` для VNET-jail'ов **не работает**
  > (`rdr.sh`: «VNET jails do not support rdr») — правило `rdr` пишем руками.

### Неделя 2 — Шаблонизация и аналитика
**Цель:** сервис описывается файлом; на этой же неделе — два изолированных
сервиса с данными и отчётами поверх них.

- **День 4 (~2 ч) — Bastillefile**
  - Переписать созданный вручную jail как **Bastillefile** — декларативное описание сервиса
  - Проверить, что `bastille create` из файла даёт тот же результат, что и ручная настройка
  - Зафиксировать: какие параметры (VNET, сервисы, пакеты) относятся к сервису, а какие — к хосту
  - **Артефакт:** `Bastillefile` типового веб-сервиса

- **День 5 (~3 ч) — PostgreSQL и Metabase в отдельных jail'ах** ← *срочная задача поднята вперёд*
  - `bastille create -B pg 15.1-RELEASE 10.10.10.20/24 bridge0 --gateway 10.10.10.1`
    и то же для `metabase` (10.10.10.21)
  - `bastille config pg set allow.sysvipc 1` — без общей памяти `initdb` падает
    с `could not create shared memory segment: Function not implemented`
  - PostgreSQL 17 внутри jail'а: `bastille pkg pg install postgresql17-server`,
    `initdb`, запуск
  - Metabase — через порт FreeBSD `databases/metabase` (тянет openjdk21), порт 3000.
    **Docker не нужен.** Ограничение: PDF-экспорт и письма с вложениями требуют
    GraalVM, которого на BSD OpenJDK нет
  - Связка: точечное правило PF для `metabase → pg:5432`; изоляция jail→jail
    сохраняется
  - Уложиться в память: `vfs.zfs.arc_max` ограничить (2 ГБ), задать `-Xmx1g` для JVM
  - **Артефакт:** два работающих jail'а, доступ к Metabase с Мака через SSH-туннель
    (`ssh -L 3000:10.10.10.21:3000` → `http://localhost:3000`)

- **День 6 (~3 ч) — Схема данных и генератор**
  - Спроектировать схему: справочники (куст, точка, категория, товар, кассир,
    дата, время) и факты (чек, позиция, платёж) + витрины `mv_sales_daily`,
    `mv_basket`, `mv_basket_mix`
  - Меню — из публичного меню сети пекарен: 10 категорий, ~53 позиции, реальные
    ценовые уровни (хлеб 78–222 ₽, кофе 119–229 ₽, торты 656–1424 ₽)
  - Генератор на Python (только стандартная библиотека, фиксированный seed):
    10 точек, 3 куста, март–май 2026 и март–май 2025, год-к-год
  - **Чеки с вымышленными кассирами**, позиции — из меню, по ценам из меню.
    **Скидок и бонусов нет** — под них и колонок в схеме не заводим
  - CSV (`sales.csv`, `sale_items.csv`, `payments.csv`, `dim_*.csv`) **не
    версионируем** — каталог в `.gitignore`, воспроизводит генератор
  - Загрузка в БД через `COPY`, сверка `count(*)` с CSV
  - **Артефакт:** генератор, меню и схема — в репозитории, сами данные — на ноде

- **День 7 (~2 ч) — Отчёты в Metabase**
  - Подключить PostgreSQL к Metabase (JDBC), собрать 6 вопросов и дашборд
  - Отчёты: продажи по кустам 2025 vs 2026 · структура ассортимента ·
    **наполненность чека** · состав чека по категориям · способы оплаты · топ позиций
  - Проверка честности BI: цифра в Metabase должна совпадать с прямым SQL —
    иначе это ошибка модели или витрины, а не «особенность Metabase»
  - **Артефакт:** дашборд + выгрузка отчётов в отчёт фазы

> **Подробный план аналитики** — в
> [`10-analytics-plan.md`](./10-analytics-plan.md): архитектура, меню, схема,
> генератор, отчёты, риски. Почему аналитика идёт именно на Дни 5–7 — там же,
> раздел «Почему аналитику можно поставить сюда».

### Неделя 3 — Переносимость, изоляция, bhyve и бенчмарк
**Цель:** честно проверить, что один и тот же сервис живёт на обеих архитектурах,
изоляция jail'ов держится, а bhyve честно проигрывает jail'у по ресурсам.

- **День 8 (~2 ч) — Переносимость arm64 ↔ amd64**
  - Поднять Bastille на `fbsd-arm` (FreeBSD 15.1 arm64, локально в UTM) и развернуть **тот же** Bastillefile
  - Теперь проверяется не только nginx, но и связка **PostgreSQL + Metabase**:
    на arm64 нужны `openjdk21` для aarch64 и свой пакет PostgreSQL
  - Что должно совпасть: структура jail'а, пакеты, сетевые настройки, пути
  - Что НЕ совпадёт: `arch` в параметре `pkg` (FreeBSD:15:amd64 vs FreeBSD:15:aarch64), и, возможно, пути под данные
  - **Артефакт:** таблица различий arm64 ↔ amd64 — это и есть артефакт переносимости

- **День 9 (~2 ч) — Изоляция, снапшоты и клоны**
  - Jail не видит файловую систему хоста (кроме явно смонтированного) и не видит процессы хоста
  - Сеть: три jail'а (`web`, `pg`, `metabase`) — изоляция по умолчанию, и **ровно одно**
    точечное исключение `metabase → pg:5432`; `web` не достучится ни до кого
  - `bastille snapshot web before-change` → изменить файл в jail'е → `bastille zfs web rollback before-change` → отката нет
  - `bastille clone web web-clone` — клон, поменять hostname, запустить оба одновременно
  - **Артефакт:** результаты проверок в отчёте фазы

- **День 10 (~2 ч) — bhyve с Debian**
  - bhyve работает **только на amd64** — на arm64 (M4 + UTM) вложенной виртуализации нет. Значит, только Selectel, то есть `fbsd-3-sel`
  - `pkg install vm-bhyve`, `vm-bhyve create` с Debian cloud image (не ISO-установка — на 2 vCPU это часы)
  - Консоль через serial, доступ к гостю с хоста
  - **Артефакт:** рабочая VM в `benchmarks/`

- **День 11 (~2 ч) — Бенчмарк jail vs bhyve**
  - Одинаковый workload: nginx, отдающий статику; `wrk -t4 -c100 -d30s`
  - Сравнить: время старта, потребление памяти, rps, размер на диске
  - Оговорка: обе платформы работают на 2 vCPU / 2 ГБ — сравнение честное только внутри этого стенда
  - **Артефакт:** `benchmarks/jail-vs-bhyve.md`

- **День 12 (~2 ч) — Финальный шаблон и автоматизация**
  - Собрать шаблон «nginx + postgresql + php-fpm» как Bastillefile — и добавить
    в него jail'ы `pg` и `metabase`: аналитика становится такой же шаблонизируемой
    частью стенда, как и веб-сервис
  - `bastille-automation.sh` — скрипт развёртывания сервиса от нуля до работающего jail'а
  - Сводный отчёт фазы, проверка чеклистов
  - **Артефакт:** `Bastillefile`, `bastille-automation.sh`, `phase-2-report.md`

## Тестирование

- [ ] Изоляция: jail не видит ФС и процессы хоста; сеть между jail'ами изолирована
- [ ] Скорость развёртывания: ≤2 минут от `bastille create` до работающего сервиса
- [ ] Snapshot test: изменить файл в jail, откатить, проверить
- [ ] Клон-тест: склонировать, поменять hostname, оба работают одновременно
- [ ] Нагрузочный smoke test: `wrk -t4 -c100 -d30s http://<ip-jail>/`
- [ ] Переносимость: один Bastillefile на arm64 и amd64 (с поправкой на `arch`)
- [ ] Аналитика: `count(*)` в БД совпадает с числом строк в CSV
- [ ] Аналитика: Metabase отвечает на `:3000` и подключается к PostgreSQL по JDBC
- [ ] Аналитика: цифра в отчёте Metabase == цифра в прямом SQL
- [ ] Аналитика: связка разрешена ровно одна — `metabase → pg:5432` работает,
      `web → pg:5432` не работает

## Известные риски и открытые решения

| Риск | Суть | Варианты |
|---|---|---|
| **Selectel не даст новый VPS** | Ресурсы в дата-центре кончились — `fbsd-1-sel` не запускается именно из-за этого. Новый VPS могут и не дать | Фолбэк: jails/Bastille → `fbsd-arm` (локально, arm64), bhyve → `fbsd-2-sel` (amd64, работает). Подробно — в [плане развёртывания](./00-fbsd-3-sel-provisioning.md) → «Фолбэк» |
| **Приватный IP новой ноды** | `fbsd-3-sel` получила `172.16.0.5`, а `from="172.16.0.2"` на реплике остался от выбывшей ноды — без правки репликация будет отвергнута | Заменить `from=` на `172.16.0.5` (День 1). **Не оставлять оба адреса**: два master'а на одну реплику = расхождение цепочки инкрементов |
| **Расхождение PF ruleset** | На новой ноде применён упрощённый `/etc/pf.conf`, а не единый `pf-ruleset.conf` v2: нет `antispoof` и `set block-policy return`, другое имя переменной SSH-порта | Сойтись с единым ruleset в День 3, когда добавляются anchor'ы Bastille. Расхождения перечислены в [`config/fbsd-3-sel/README.md`](../../config/fbsd-3-sel/README.md) |
| **Порядок правил в PF** | В `pf-ruleset.conf` v2.1 разрешающие правила стояли **выше** `block in all`. В PF выигрывает **последнее совпавшее** правило («For `block` and `pass`, the last matching rule decides what action is taken», `pf.conf(5)`), поэтому catch-all перебивал бы разрешение — SSH на ноде отвалился бы. Ошибка выросла из неверной формулировки в [`02-pf-vs-iptables.md`](../phase-1/02-pf-vs-iptables.md): там было написано, что PF работает по первому совпадению | Исправлено в v2.2 и v3.1: `block in all` выше разрешений, разрешения — ниже catch-all. На Дне 3 — снять фактическое состояние `pfctl -sr` и сверить **порядок** правил, а не только их наличие |
| **`nullok` вырождает второй фактор** | `pam_google_authenticator ... nullok` + `sufficient` = для пользователя без TOTP PAM возвращает успех, не спрашивая ничего. При `AuthenticationMethods publickey,keyboard-interactive:pam` второй фактор становится формальностью | Убрать `nullok`. Разбор — в [`config/fbsd-3-sel/README.md`](../../config/fbsd-3-sel/README.md) |
| **Путь к CRL расходился** | На `fbsd-3-sel` в `ca.conf` был `RevokedKeys /etc/ssh/revoked_keys`, в документации — `/etc/ssh/ca/revoked_keys`. CRL, положенный не по тому пути, не загрузится, и отзыв не сработает **молча** | **Исправлено 2026-10-28:** нода переведена на `/etc/ssh/ca/`, раскладка на всём стенде единая |
| **RAM под bhyve** | Гостю 512 МБ; на 4 ГБ было бы впритык | На `fbsd-3-sel` после апгрейда 8 ГБ — вопрос снят, гостю можно дать 1 ГБ |
| **pkgbase на FreeBSD 15** | Базовая система в 15.x управляется через `pkg`, workflow Bastille другой, чем на 14.x | Учесть при bootstrap: `bastille bootstrap --pkgbase 15.1-RELEASE` |
| **VNET и PF** | NAT-заглушка в ruleset закомментирована с Фазы 1; Bastille ждёт своих anchor'ов, которых у нас нет | Добавлено в v2.2/v3.1: `table <jails>`, `rdr-anchor "rdr/*"`, `anchor "bastille/*"`, `set skip на группу lo`. **NAT — по подсети `10.10.10.0/24`, а не по таблице `<jails>`**: Bastille наполняет `<jails>` только для jail'ов без VNET (см. `start.sh` в исходниках 1.4.4) |
| **Физический интерфейс в мосте** | `bastille setup bridge <if>` добавляет `<if>` в мост, а на FreeBSD 15 адрес интерфейсу-члену моста назначать нельзя (Handbook, «VNET Jails»); у `vtnet0` — единственный адрес ноды | Мост создаём сами, без физического интерфейса: `bridge0` только с epair'ами jail'ов, адрес шлюза `10.10.10.1/24` на самом мосте |
| **Bastille на 15.1** | Поддержка официальная — Getting Started Bastille построен на свежей FreeBSD 15.1 | Риска нет, но документацию надо читать именно по 15.x |
| **bhyve только на amd64** | На M4 вложенной виртуализации нет, локально bhyve не запустить | Задача выполняется только в Selectel — на `fbsd-3-sel` |
| **RAM под аналитику** | PostgreSQL (~300 МБ) + JVM Metabase (~1,3 ГБ) + ZFS ARC + bhyve — на прежних 4 ГБ это было впритык | **Снято апгрейдом 2026-11-28: 4 vCPU / 8 ГБ.** Всё равно ограничиваем `vfs.zfs.arc_max` (2 ГБ), задаём `-Xmx1g` для Metabase, `bastille limits` — мягкий. Подробно — в [`10-analytics-plan.md`](./10-analytics-plan.md) |
| **Metabase без GraalVM** | PDF-экспорт дашбордов и письма с вложениями на BSD OpenJDK не работают (нужен GraalVM — только Linux/Windows) | Не чинится, фиксируется как ограничение. Сами отчёты на экране работают |
| **PostgreSQL в jail и общая память** | Без `allow.sysvipc` `initdb` падает: `could not create shared memory segment: Function not implemented` | `bastille config pg set allow.sysvipc 1` **до** `initdb`. Поддерживается `bastille config` 1.4.4 |
| **Изоляция jail→jail мешает связке** | Ruleset v3.1 запрещает трафик между jail'ами, а Metabase ходит в PostgreSQL по сети | Точечное правило PF: `pass in on $jail_if from 10.10.10.21 to 10.10.10.20 port 5432 keep state` — выше `block in all` |
| **CSV на 150–200 МБ** | Такой объём нельзя класть в публичный git | Генератор с фиксированным seed в репозитории, CSV не версионируем, каталог в `.gitignore` |
| **Приватный ключ `zfs_repl`** | Ключ лежал в `/root/.ssh/` на выбывшей ноде — казалось, он потерян | **Оказалось, уцелел в бэкапе (KeePassXC)** — на новом master'е переиспользован, ротация не потребовалась. Процедура ротации с отзывом старого сертификата осталась в плане как регламент |

## Ключевые решения

*(заполняется по ходу)*

## Грабли и открытия

*(заполняется по ходу)*

## Метрики

*(заполняется по ходу)*

## Артефакты

- `00-fbsd-3-sel-provisioning.md` — план развёртывания нового master'а и DR-восстановления
- `Bastillefile` — типовой веб-сервис (nginx + postgresql + php-fpm)
- `bastille-automation.sh` — скрипт развёртывания сервиса
- `benchmarks/jail-vs-bhyve.md` — сравнение производительности
- `phase-2-report.md` — отчёт по фазе с реальными выводами команд
- `01-jails-vs-containers.md`, `02-bastille-vs-others.md`, `03-vnet-and-network.md`, `04-zfs-and-jails.md` — теоретические заметки
- `10-analytics-plan.md` — план Дней 5–7: архитектура jail'ов, меню и схема БД, генератор, отчёты
- `docs/phase-2/scripts/generate-sales.py` — генератор синтетических данных о продажах (фиксированный seed); добавляется в git принудительно — каталог `scripts/` игнорируется
- `docs/phase-2/scripts/schema.sql` — DDL схемы и витрины

## Что дальше

После Фазы 2:
- **Фаза 3** — HA: CARP, lagg, HAProxy (3 недели)
- **Фаза 4** — Ansible: IaC всего, что настроено руками за Фазы 0–3
