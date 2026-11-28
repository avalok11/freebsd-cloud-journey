# FreeBSD Private Cloud — от рук к продукту

**Проект:** восстановление hands-on экспертизы FreeBSD и построение продуктового решения «Private Cloud для среднего бизнеса».

**Автор:** Алексей — ИТ-директор, 15 лет управления, hands-on практика с FreeBSD 4.x/Postfix/Apache в 2002–2011, перерыв 2011–2026, восстановление экспертизы в 2026. С 2011 по 2026 — приоритетно управленческая работа (ИТ-директор), при этом всегда в прямом подчинении команды инфраструктуры и DevOps, личное участие в архитектурных решениях и сложных инцидентах.

**Горизонт:** 4–6 месяцев, ~10 ч/неделю, параллельно с курсом «DevOps-инженер с нуля» на netology.ru.

**Финальная цель:** production-ready кластер FreeBSD с горизонтальным масштабированием, резервированием и восстановлением, плюс сравнительная теоретическая база с Linux-миром. Целевой сегмент — SMB с собственной инфраструктурой и болями по безопасности/надёжности/производительности.

---

## Что в этом репозитории

Публичный портфолио-проект. Внутри:

- [`roadmap.md`](./docs/roadmap.md) — детальный план обучения по 8 фазам, 22 недели, с теорией, практикой, тестированием и артефактами.
- [`architecture.md`](./docs/architecture.md) — целевая архитектура кластера (Mermaid-диаграмма).
- [`config/`](./config/) — конфиги нод **лабораторного стенда** в том виде, в каком они реально применены. Не боевые: боевые живут в приватном `infra-configs`.
- `docs/phase-N/` — папки по фазам. Внутри каждой:
  - **`NN-тема.md`** — короткие теоретические заметки (3–15 минут чтения) по темам данной фазы. Без воды, с привязкой к нашему стеку и сравнением с Linux.
  - **`README.md`** — отчёт по фазе: что сделано, что получилось, грабли, графики, выводы.

**Чего здесь НЕТ:** реальных конфигов инфраструктуры заказчика, доменов и сертификатов. Публичные IP замазаны, приватные адреса стенда показаны как есть — это номера внутри RFC 1918 (`172.16.0.0/16`, `192.168.64.0/24`), они не маршрутизируются в интернете и ничего не раскрывают. Папка `config/` — исключение из этого правила в сторону лаборатории: там конфиги **учебного** стенда, они нужны как исходники для ролей Ansible Фазы 4. Всё остальное живёт в приватном репозитории `infra-configs` в Gitea внутри кластера.

## Стек

| Слой | Технология | Зачем |
|---|---|---|
| ОС | FreeBSD 14.3 / 15.1 (amd64, arm64) | Базовое знание, проверенная стабильность, ZFS из коробки |
| Изоляция | Bastille (jails) | Лёгкие контейнеры BSD, мгновенный snapshot/clone |
| Хранилище | ZFS | Снапшоты, репликация, шифрование |
| Сеть | PF, lagg (LACP), CARP | Файрвол, агрегация каналов, отказоустойчивость IP |
| Виртуализация | bhyve (только amd64) | Полноценные гости Linux/Windows |
| Балансировка | HAProxy | L7 балансировка с health checks |
| Автоматизация | Ansible | Декларативный IaC, push-модель |
| Мониторинг | Prometheus + Grafana + Loki + Alertmanager | Метрики, логи, алерты |
| Бэкапы | ZFS snapshot + Restic | Стратегия 3-2-1 |
| Self-hosted git | Gitea | Приватные репозитории с конфигами |
| SSH | OpenSSH + sshguard + pam_google_authenticator | Ключи + TOTP, без fail2ban |

## Сравнение с Linux-стеком (для заказчика)

| Задача | FreeBSD-вариант | Linux-аналог | Почему выбираем BSD |
|---|---|---|---|
| Изоляция сервисов | Bastille/jails | Docker / LXC | Мгновенный snapshot/clone на уровне ZFS, без overlayfs |
| Хранилище | ZFS | LVM+ext4, btrfs, ZFS-on-Linux | ZFS нативно, проверено 15+ лет |
| Файрвол | PF | iptables / nftables | Проще синтаксис, anchors для иерархии |
| Отказоустойчивость IP | CARP | VRRP / keepalived | Встроен в ОС, без демонов |
| Виртуализация | bhyve | KVM/QEMU | Проще управление через vm-bhyve |
| Лицензия | BSD | GPL | Можно форкнуть и закрыть код |

## Документация

### План и архитектура

- [`docs/roadmap.md`](./docs/roadmap.md) — полный план по фазам
- [`docs/architecture.md`](./docs/architecture.md) — диаграмма целевой архитектуры

### Фаза 0.1 — SSH Certificate Authority (мини-CA) (завершена)

- [`docs/phase-0.1/README.md`](./docs/phase-0.1/README.md) — план и чек-листы по настройке мини-CA на `fbsd-ca-sel` (отдельная нода в Selectel)

### Фаза 0 — Подготовка стенда (завершена)

- [`docs/phase-0/01-bsd-vs-linux.md`](./docs/phase-0/01-bsd-vs-linux.md) — философия ядра BSD vs Linux, лицензии, что это значит для продакшена
- [`docs/phase-0/02-freebsd-architecture.md`](./docs/phase-0/02-freebsd-architecture.md) — что под капотом FreeBSD 14/15, сравнение с RHEL/Debian, нюанс arm64 vs amd64
- [`docs/phase-0/03-stack-choice.md`](./docs/phase-0/03-stack-choice.md) — почему Bastille + ZFS + PF + CARP, а не Docker + ext4 + iptables
- [`docs/phase-0/04-scaling.md`](./docs/phase-0/04-scaling.md) — вертикальное vs горизонтальное масштабирование
- [`docs/phase-0/05-shells.md`](./docs/phase-0/05-shells.md) — разделение ролей: tcsh для интерактива, bash+Python для скриптов
- [`docs/phase-0/06-hybrid-stand.md`](./docs/phase-0/06-hybrid-stand.md) — почему ноутбук не часть кластера, динамический IP не баг

### Фаза 1 — FreeBSD актуальный: сеть, ZFS, базовый сервисный SSH (завершена)

**Отчёт по фазе** — доступ, безопасность, структура стенда, решения:

- [`docs/phase-1/README.md`](./docs/phase-1/README.md) — чеклисты, план по дням, ключевые решения, грабли

**Технические детали и механизмы ZFS** — команды, реальный вывод, параметры:

- [`docs/phase-1/phase-1-zfs-report.md`](./docs/phase-1/phase-1-zfs-report.md) — пулы и датасеты, снапшоты, шифрование, репликация, failover

**Артефакты:**

- [`docs/phase-1/service-ssh-setup.md`](./docs/phase-1/service-ssh-setup.md) — сервисная учётка `zfs-repl`: ограничения в `AuthorizedPrincipalsFile`, права через `zfs allow`, тесты
- [`docs/phase-1/zfs-replication.sh`](./docs/phase-1/zfs-replication.sh) — скрипт репликации (POSIX sh, запуск от root на master)
- [`docs/phase-1/pf-ruleset.conf`](./docs/phase-1/pf-ruleset.conf) — единый PF ruleset для нод стенда (на `fbsd-3-sel` применяется с Дня 3 Фазы 2)

**Теоретические заметки:**

- [`docs/phase-1/01-network-stack.md`](./docs/phase-1/01-network-stack.md) — сетевой стек FreeBSD vs Linux: ifconfig vs ip, netstat vs ss, rc.conf
- [`docs/phase-1/02-pf-vs-iptables.md`](./docs/phase-1/02-pf-vs-iptables.md) — PF vs iptables/nftables, история, синтаксис
- [`docs/phase-1/03-zfs-advanced.md`](./docs/phase-1/03-zfs-advanced.md) — ZFS продвинутый: ARC, zpool, dataset, snapshot, send/receive, encryption, dedup
- [`docs/phase-1/04-bhyve-vs-kvm.md`](./docs/phase-1/04-bhyve-vs-kvm.md) — bhyve vs KVM vs VMware ESXi, нюанс arm64

### Фаза 2 — Виртуализация и изоляция: jails, bhyve, Bastille, аналитика в jail'ах (в работе: Дни 0–2 выполнены, День 3 в работе; Дни 5–7 — аналитика)

**Отчёт по фазе** — команды, реальный вывод, параметры, технические грабли:

- [`docs/phase-2/phase-2-report.md`](./docs/phase-2/phase-2-report.md) — День 0: развёртывание `fbsd-3-sel`; День 1: восстановление данных с реплики; День 2: установка Bastille и bootstrap; День 3: первый jail с VNET

**План и артефакты:**

- [`docs/phase-2/README.md`](./docs/phase-2/README.md) — план по неделям и дням, риски, критерии тестирования
- [`docs/phase-2/00-fbsd-3-sel-provisioning.md`](./docs/phase-2/00-fbsd-3-sel-provisioning.md) — развёртывание `fbsd-3-sel` **в дополнение** к выбывшему `fbsd-1-sel` и восстановление данных с реплики
- [`config/fbsd-3-sel/`](./config/fbsd-3-sel/) — конфиги ноды в том виде, в каком применены: PF, sshd, PAM, CA, rc.conf

**Теоретические заметки:**

- [`docs/phase-2/01-jails-vs-containers.md`](./docs/phase-2/01-jails-vs-containers.md) — как устроена изоляция в ядре FreeBSD, сравнение с Docker/LXC
- [`docs/phase-2/02-bastille-vs-others.md`](./docs/phase-2/02-bastille-vs-others.md) — модель Bastille, типы jail'ов, Bastillefile, pkgbase на 15.x
- [`docs/phase-2/03-vnet-and-network.md`](./docs/phase-2/03-vnet-and-network.md) — VNET: свой сетевой стек, `bridge` + `epair`, NAT и `rdr`
- [`docs/phase-2/04-zfs-and-jails.md`](./docs/phase-2/04-zfs-and-jails.md) — jail в ZFS-датасете: снапшоты, клоны, делегирование датасетов
- [`docs/phase-2/10-analytics-plan.md`](./docs/phase-2/10-analytics-plan.md) — Дни 5–7: PostgreSQL и Metabase в отдельных jail'ах, меню и схема данных, генератор синтетических данных, отчёты

**Связанные заметки Фазы 1:**

- [`docs/phase-1/02-pf-vs-iptables.md`](./docs/phase-1/02-pf-vs-iptables.md) — PF vs iptables/nftables, история, синтаксис
- [`docs/phase-1/03-zfs-advanced.md`](./docs/phase-1/03-zfs-advanced.md) — ZFS продвинутый: ARC, zpool, dataset, snapshot, send/receive, encryption, dedup
- [`docs/phase-1/04-bhyve-vs-kvm.md`](./docs/phase-1/04-bhyve-vs-kvm.md) — bhyve vs KVM vs VMware ESXi, нюанс arm64

## Контакты

- LinkedIn: [https://www.linkedin.com/in/alexeyyarkov/]
- Telegram: [@avalok]
- Email: [alexey.yarkov@gmail.com]
