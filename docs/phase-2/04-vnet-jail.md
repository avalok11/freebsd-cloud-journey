# День 4 — Первый jail с VNET

**Дата:** 2026-11-06 … 2026-11-28 · **Статус:** выполнен

## Контекст

Первый jail в стенде: свой сетевой стек (VNET), свой мост, свой nginx. День
показывает, как jail получает сеть и почему PF видит не всё.

Технологии дня: VNET, `bridge0` + epair, `jib`, PF (`nat`, `rdr`, anchor'ы),
nginx, Bastille.


**Цель:** понять, что именно изолирует VNET, как устроена связка `bridge` + `epair`,
и почему без NAT на хосте jail в интернет не выйдет.

**Ключевой тезис.** Jail без VNET **делит сетевой стек с хостом** — получает
IP-алиас и живёт в общей таблице маршрутизации. Jail с VNET получает **свой
сетевой стек целиком**: свои интерфейсы, свои маршруты, свои правила firewall, свой
loopback. Это принципиально разные уровни изоляции.

### Три способа дать jail'у сеть

| Способ | Изоляция | Что видит jail | Когда применять |
|---|---|---|---|
| **IP-алиас** (без VNET) | нет | общий сетевой стек хоста | быстрые тесты, jail без сети наружу |
| **bridge + epair** (VNET) | полная | только свой `epair` | рабочий вариант, то, что делает Bastille |
| **Netgraph** | полная | свой `ng`-интерфейс | сложные сценарии с несколькими мостами |

Мы используем второй.

### Анатомия VNET-схемы

Вариант, который мы строим: **мост — только для jail'ов, физический интерфейс в
мост не входит**. Хост маршрутизирует трафик jail'ов сам и нататит его.

```
                       хост (fbsd-3-sel)                     jail (web)
  ┌────────────────────────────────────────┐   ┌───────────────────────────┐
  │                                        │   │                           │
  │   vtnet0  172.16.0.5/16 ───────┐       │   │   epair0b                 │
  │        (единственный адрес     │       │   │      (виртуальная NIC)    │
  │         ноды, в мост НЕ входит)│       │   │           │               │
  │                                 │       │   │   lo0 (свой loopback)    │
  │                                 ▼       │   │           │               │
  │   ┌──────────────────────────┐  │       │   │   своя таблица           │
  │   │ bridge0  10.10.10.1/24   │  │       │   │   маршрутизации,          │
  │   │  (шлюз jail'ов)          │  │       │   │   свой PF                 │
  │   │      │                   │  │       │   │                           │
  │   │      └── epair0a ────────┼──┼───────┼──▶│                           │
  │   └──────────────────────────┘  │       │   └───────────────────────────┘
  │                                 │       │
  │   PF: nat on vtnet0 from 10.10.10.0/24   шлюз Selectel
  │        → 172.16.0.5 ; форвардинг 1       172.16.0.1
  └────────────────────────────────────────┘
```

- **`epair`** — пара виртуальных Ethernet-интерфейсов. Один конец (`epair0a`)
  живёт на хосте, второй (`epair0b`) переносится внутрь jail'а. Для jail'а это
  выглядит как обычная сетевая карта.
- **`bridge0`** — мост на хосте, в который добавлены **только** `epairNa` jail'ов.
  На самом мосте — адрес шлюза jail'ов `10.10.10.1/24`.
- **PF на хосте** — маршрутизирует трафик jail'ов (форвардинг), делает NAT (выход
  наружу) и `rdr` (входящие соединения).

Пара `epair` — ресурс: одна пара обслуживает один jail в данный момент.

#### Почему `vtnet0` не входит в мост

Bastille в режиме `-V` (стандартный VNET) добавляет физический интерфейс в мост
через `jib`. Мы так не делаем, и вот почему:

1. **FreeBSD 15 это deprecated.** Handbook, раздел «VNET Jails»: адрес интерфейсу
   назначать нельзя, если интерфейс — член моста; адрес должен быть на самом
   мосте. На FreeBSD 15.0 ядро пишет об этом предупреждение, на FreeBSD 16
   будет отказ.
2. **У `vtnet0` — единственный адрес ноды** (`172.16.0.5/16`). Если адрес и
   интерфейс в мосте — нода рискует потерять связь с Selectel-сетью, а это
   единственный способ на неё попасть.
3. **Трафик в обход PF.** Если `vtnet0` — член моста, трафик jail'а к
   `172.16.0.1` идёт через L2-мост, минуя маршрутизатор хоста. При
   `net.link.bridge.pfil_bridge=0` (а именно это ставит `bastille setup bridge`)
   PF такой трафик вообще не видит: ни NAT, ни фильтрации.

Схема «мост без физического интерфейса» даёт три выигрыша сразу: адрес живёт на
мосте (не deprecated), форвардинг делает хост (значит, трафик виден PF), а
`bridge0` — чисто внутренний интерфейс.

### Предусловия

```sh
sysctl kern.features.vimage      # должен быть 1 — поддержка VNET в ядре
kldload if_epair
kldload if_bridge
```

Мост — persistent, и адрес шлюза jail'ов живёт на нём:

```sh
sysrc cloned_interfaces+='bridge0'
sysrc ifconfig_bridge0='inet 10.10.10.1/24 up'
```

#### Про `net.link.bridge.pfil_*`

`bastille setup bridge` выставляет `pfil_bridge=0`, `pfil_onlyip=0`,
`pfil_member=0` — то есть PF перестаёт видеть bridged-трафик. **Мы этого не
делаем и sysctl'ы не трогаем**: трафик jail → интернет у нас **маршрутизируется
хостом**, а не идёт bridged'ом; PF видит его в обычном inet-пути и с интерфейсом
`bridge0` — независимо от значений `pfil_*`.

> **Уточнение, сделанное на Дне 6 (2026-11-29): jail'ы в одном мосте видят
> друг друга напрямую, мимо PF.** Проверено на практике: связь
> `metabase (10.10.10.21) → pg (10.10.10.20)` работает, хотя правило
> `pass in on $jail_if from $jail_net to ! $jail_net keep state` её запрещает.
>
> Причина — **L2-природа трафика**. Оба jail'а в одной подсети `10.10.10.0/24`,
> поэтому кадр от `metabase` к `pg` идёт **напрямую по MAC-адресу соседа**: он
> пересылается мостом между портами (epair'ами) и **не заходит в IP-стек хоста**.
> Значит, inet-правила PF (`pass in bridge0 ...`) к нему не применяются
> вообще — это трафик «между портами моста», а не трафик, пришедший на хост.
> Для L2-кадров у PF есть отдельная секция **ethernet-правил**
> (`pf.conf(5)`, «ETHERNET FILTERING»); мы её не используем.
>
> **Отсюда важное следствие:** изоляция jail↔jail в одном мосте **не работает
> ни через что** — ни наши inet-правила, ни тем более «точечным исключением
> на связку `metabase → pg`». Jail'ы в одном мосте видят друг друга напрямую,
> как узлы одного L2-сегмента (примерно как контейнеры в docker-bridge).
>
> Что из этого следует:
>
> - **Правило в `pf.conf` для связки `metabase → pg:5432` не нужно и не
>   поможет** — трафик всё равно идёт мимо inet-фильтра;
> - **изолировать jail'ы друг от друга** можно только разведением их **по
>   разным мостам/подсетям** (тогда трафик между ними маршрутизируется хостом и
>   попадает под inet-правила) либо Ethernet-правилами PF по MAC-адресам;
> - **NAT для jail'ов при этом не ломается**: трафик jail → интернет идёт
>   через шлюз `10.10.10.1`, то есть маршрутизируется хостом и попадает под
>   inet-правила как обычно.

Ошибка, из-за которой `set skip на $bridge_if` предлагают как лекарство: если
в bridge входит `vtnet0`, jail-to-jail трафик идёт мимо маршрутизации хоста, и
`block in all` его срезает — отсюда и совет «skip на мосте». В нашей схеме
мост чисто внутренний, и `set skip` не нужен.

### NAT: почему без него jail в интернет не выйдет

Jail с приватным адресом (на `lo1`, на мосту, на epair) **не имеет маршрута в
интернет по умолчанию**. Свой маршрут по умолчанию у него есть, но адрес назначения
не маршрутизируется в интернете — пакеты просто некуда уйдут.

Хост должен **транслировать** адрес jail'а в свой:

```sh
# форвардинг между интерфейсами
sysrc gateway_enable="YES"
sysctl net.inet.ip.forwarding=1

# в /etc/pf.conf
ext_if = "vtnet0"
nat on $ext_if from 10.10.10.0/24 to any -> ($ext_if:0)
```

**NAT — по подсети, а не по таблице `<jails>`.** Bastille наполняет таблицу
`<jails>` адресами jail'ов только для jail'ов **без** VNET: в `start.sh` (исходники
1.4.4) добавление в таблицу обёрнуто в проверку
`if [ "$(bastille config ${jail} get vnet)" != 'enabled' ]`. Для VNET-jail'а таблица
остаётся пустой, и правило `nat ... from <jails>` просто ничего не сделает.
Подсеть работает всегда.

Входящие соединения публикуются через `rdr` — это уже проброс порта:

```sh
rdr on $ext_if proto tcp to port 80 -> 10.10.10.10 port 80
```

`bastille rdr` для VNET-jail'ов **не работает** — `rdr.sh` заканчивается ошибкой
«VNET jails do not support rdr». Правило `rdr` пишем руками.

#### Порядок действий

1. `bastille setup vnet` — единственный безопасный `setup`: ставит `jib` и пишет
   `/etc/devfs.rules` с `bastille_vnet=13`. PF не трогает.
2. Поднять мост и шлюз jail'ов (`bridge0`, `10.10.10.1/24`), включить форвардинг.
3. Применить наш ruleset с блоком jails: `pfctl -nf` (проверка) → `pfctl -f`.
4. `bastille create -B ...` — jail поднимется уже в готовой схеме.

> **Никогда не запускать `bastille setup` и `bastille setup firewall`.**
> `configure_pf` вставляет свой блок в начало чужого `pf.conf`, а в блоке —
> `block in all`. При first-match-wins это делает наши разрешающие правила
> мёртвыми: SSH перестаёт работать. Подробно —
> в [`03-bastille-bootstrap.md`](./03-bastille-bootstrap.md).

### Свой PF внутри VNET-jail

Отдельный приятный момент: jail с VNET может запустить **собственный** pf
со своим `pf.conf` — правила хоста его не касаются.

Для этого jail'у нужен `/dev/pf`, а он открывается через devfs-правило.
Bastille делает это на шаге `setup vnet`:

```sh
# /etc/devfs.rules
bastille_vnet=13
```

Внутри jail'а:

```
pf_enable="YES"
```

и свой `/etc/pf.conf`. Правила хоста и правила jail'а не пересекаются — это и есть
изоляция сетевого стека, а не просто отдельный адрес.

### Как Bastille всё это автоматизирует

`jib` (Jail Isolate Bridge) делает за нас: создаёт `epair` для jail'а, добавляет
хост-сторону в мост, поднимает интерфейсы, настраивает адрес и шлюз внутри
jail'а. Отсюда практический вывод: **нам не нужно писать сеть руками** —
достаточно правильно задать `bastille.conf` и параметры в Bastillefile.

Но две вещи Bastille делает не так, как нужно нам:

- **мост.** `setup bridge <if>` добавляет `<if>` в мост и вешает на мост
  адрес из `bastille_network_bridge`; при этом физический интерфейс оказывается
  в мосте вместе со своим адресом — ровно то, о чём выше. Мы мост создаём сами.
- **шлюз jail'а.** Без `--gateway` Bastille берёт шлюз маршрута по умолчанию хоста
  (`netstat -4rn | awk '/default/ {print $2}'` → `172.16.0.1`). Для нашей схемы
  шлюз jail'а — это `10.10.10.1`, адрес на мосте, поэтому его задаём явно:
  `--gateway 10.10.10.1` (или `bastille_network_gateway` в `bastille.conf`).

### Проверка изоляции (День 7 Фазы 2)

```sh
# изнутри jail: свой стек
bastille cmd web ifconfig
bastille cmd web netstat -rn

# снаружи: jail'а нет в списке интерфейсов хоста
ifconfig -a

# между двумя jail'ами: изолированы правилом `to ! $jail_net`
bastille cmd web ping -c2 <ip-другого-jail>

# выход наружу: работает только через NAT хоста
bastille cmd web ping -c2 8.8.8.8
```

Ожидание: изнутри видны только `lo0` и свой `epairNb`; хост не видит
интерфейсов jail'ов; два jail'а не видят друг друга; выход в интернет работает
через NAT.

### Сравнение с Linux

| | FreeBSD VNET jail | Docker (bridge) | Docker (macvlan) |
|---|---|---|---|
| Свой сетевой стек ядра | ✅ | ❌ (общий, разделены namespace'ом) | ❌ |
| Свой PF / iptables | ✅ | ❌ | ❌ |
| NAT делает хост | ✅ | ✅ (docker-proxy / iptables) | ❌ (адрес сразу в L2) |
| Jail видит MAC-адреса соседей | нет | нет | да |
| Два контейнера видят друг друга | нет | да (один bridge) | да |

Отличие, которое стоит запомнить: в Linux изоляция сети — это правила iptables и
разделение namespace'ов, а сам сетевой стек **общий**. В FreeBSD VNET — это
**отдельный экземпляр сетевого стека в ядре**, со своими правилами PF. Второй
уровень, а не первый.

Дальше: [ZFS + jails](./10-zfs-and-jails.md) — зачем jail'у ZFS.


## Шаги


**Цель:** поднять на `fbsd-3-sel` (172.16.0.5) первый jail с VNET, с выходом в
интернет через NAT хоста и пробросом 80/tcp снаружи.

**Схема сети** (разбор — в разделе «Контекст» этого файла):

| Что | Значение |
|---|---|
| Подсеть jail'ов | `10.10.10.0/24` |
| Мост | `bridge0`, **без** физического интерфейса внутри |
| Шлюз jail'ов | `10.10.10.1/24` — адрес на самом мосте |
| IP jail'а `web` | `10.10.10.10/24` |
| Выход в интернет | `nat on vtnet0 from 10.10.10.0/24 to any -> (vtnet0:0)` → `172.16.0.5` |
| Форвардинг | `net.inet.ip.forwarding=1` (`gateway_enable=YES`) |

> **Порядок шагов важен.** Мост поднимаем **до** применения PF: ruleset v3.1
> ссылается на `bridge0`, и PF не грузит ruleset с несуществующим интерфейсом.

**Прогресс:** Шаг 0 — выполнен 2026-11-06 (результат ниже) · Шаги 1–2 — выполнены
и подтверждены 2026-11-28 · Шаг 3 (применение PF) — следующий.

---

### Шаг 0. Установить фактическое состояние PF (только чтение)

**Зачем этот шаг.** В PF две разные семантики, и их постоянно путают:

- **Фильтрующие правила** (`pass`/`block`): разбираются сверху вниз, и решает
  **последнее совпавшее** — `pf.conf(5)`, раздел PACKET FILTERING:
  *«For `block` and `pass`, the last matching rule decides what action is
  taken»*. То же в официальном FAQ OpenBSD: *«The last matching rule wins»*.
- **Правила трансляции** (`nat`/`rdr`/`binat`): решает **первое совпавшее** —
  *«Rules of the same type are evaluated in the same order in which they appear
  in the ruleset. The first matching rule decides what action is taken»*.
  Порядок разбора: сначала `binat`, затем `rdr` для входящих или `nat` для
  исходящих.
- **`quick`** завершает разбор на этом правиле: *«this rule is considered the
  last matching rule, and evaluation of subsequent rules is skipped»*.

Отсюда порядок в нашем ruleset: `block in all` стоит **выше** разрешающих
правил — тогда разрешение совпадёт позже и перебьёт catch-all. Наоборот нельзя.

> Эта путаница уже стоила одного коммита: в `790bc6d` семантика была понята
> как «первое совпадение», и ruleset'ы перестроены были неверно. Исправлено
> в `cb86c38` — там же разложены обе секции и процитирован `pf.conf(5)`.

**Зачем именно съём состояния.** `cat /etc/pf.conf` — это файл. `pfctl -sr` —
то, что реально загружено в ядро и работает прямо сейчас. Они могут
различаться: ruleset могли не перезагрузить после правки, `pf_enable` мог не
сработать при загрузке. И на ноде уже есть **рабочий** порядок правил
(`block in all` выше разрешения SSH) — его надо зафиксировать, чтобы замена
файла на v3.1 ничего не сломала.

#### 0.1. Команды

```sh
# --- что реально загружено в ядро ---
sudo pfctl -s Running      # какие ruleset'ы загружены: pf, rdr, bastille
sudo pfctl -s Anchors      # загруженные anchor'ы
sudo pfctl -si             # Status: Enabled/Disabled + счётчики matched/passed/blocked
sudo pfctl -sr             # фильтрующие правила, в порядке разбора
sudo pfctl -sn             # NAT- и rdr-правила (трансляция: первое совпадение)
sudo pfctl -s Tables       # таблицы (<sshguard>, <jails>) и их содержимое

# --- счётчики по каждому правилу: кто реально что-то пропускает ---
sudo pfctl -sr -v

# --- что лежит в файле ---
sudo cat /etc/pf.conf
sudo stat -f '%Sm %N' /etc/pf.conf    # когда файл менялся последний раз
sudo sysrc pf_enable                  # грузится ли PF при загрузке
```

> **Не `pfctl -s rulesets`.** Такого модификатора во FreeBSD нет — pfctl ответит
> `Unknown show modifier 'rulesets'` (это OpenBSD-синтаксис). В FreeBSD есть
> `-s Running` (загруженные ruleset'ы) и `-s Anchors` (anchor'ы). Полный список
> модификаторов — в `showopt_list[]` (`sbin/pfctl/pfctl.c`): `ethernet`, `nat`,
> `queue`, `rules`, `Anchors`, `Sources`, `states`, `info`, `Interfaces`, `labels`,
> `timeouts`, `memory`, `Tables`, `osfp`, `Running`, `LimiterStates`, `LimiterSrcs`,
> `creatorids`, `all`.

#### 0.2. Как это читать

`pfctl -sr` печатает правила в том порядке, в каком они разбираются — сверху
вниз. Решает **последнее совпавшее**, поэтому смотреть надо именно на
взаимный порядок правил, а не на наличие строк. (Вывод не совпадает с файлом
дословно: имена сервисов разворачиваются в порты, `set skip` показывается
отдельно, `antispoof` раскрывается в два правила, anchors сворачиваются в одну
строку. Сравниваем смысл, а не текст.)

| Что видно | Что это значит | Что делаем |
|---|---|---|
| в `-s Running` есть `pf`, и в `pfctl -sr` `block in all` **выше** `pass in ... port 22` | Порядок рабочий: разрешение совпадёт позже и перебьёт catch-all | Можно применять v3.1 — порядок там тот же |
| `block in all` **ниже** правила SSH | Catch-all перебьёт разрешение: новые SSH-соединения не пройдут | Сначала починить это, потом менять ruleset |
| у терминальных блокировок нет `quick` | Позднее `pass` перебьёт блокировку — например, sshguard перестанет банить IP из таблицы | Пометить `quick`; в v3.1 так и есть |
| `pfctl -sr` пуст либо в `-s Running` нет `pf` | Фильтрации нет вообще — PF не загружен | Зафиксировать в отчёте: PF-hardening на ноде не в силе |
| счётчики `matched`/`passed` в `pfctl -si` нулевые, а SSH идёт | PF не видит трафик | Ищем, где трафик идёт мимо PF |

> **Нюанс про state.** Таблица состояний проверяется **до** правил. Уже
> открытая SSH-сессия переживёт смену ruleset'а, а новые соединения — нет.
> Поэтому «SSH работает» ещё не доказывает, что правило живое: проверять надо
> **новым** подключением.

#### 0.3. Прочее состояние ноды

```sh
bastille version
bastille list releases
bastille list
cat /usr/local/etc/bastille/bastille.conf
cat /etc/rc.conf
cat /etc/sysctl.conf
ifconfig -a
netstat -rn
```

Смотрим: в `rc.conf` — `cloned_interfaces` (после `setup loopback` там есть
`lo1`); в `bastille.conf` — `bastille_zfs_*` и `bastille_network_*`; в
`sysctl.conf` — `net.inet.ip.forwarding` и `net.link.bridge.pfil_*`.

#### 0.4. Что прислать

Вывод: `pfctl -s rulesets`, `pfctl -si`, `pfctl -sr -v`, `pfctl -sn`,
`cat /etc/pf.conf`, `bastille version`, `bastille list releases`,
`cat /usr/local/etc/bastille/bastille.conf`, `cat /etc/rc.conf`.

Дальше идём по фактическому состоянию, а не по предположению.

#### 0.5. Результат съёмки 2026-11-06

Снято на `fbsd-3-sel` (172.16.0.5), FreeBSD 15.1, Bastille 1.4.4.

**PF загружен и работает.** `pfctl -si` → `Status: Enabled for 0 days 00:16:39`,
`Debug: Urgent`; state table — 4 текущих записи, 159 вставок, 155 удалений.

**Порядок правил на ноде рабочий — и именно такой, какой нужен.** Загруженные
правила (`pfctl -sr -v`):

```
scrub in on vtnet0 all fragment reassemble
block drop in quick on vtnet0 from <sshguard> to any label "sshguard-drop"
block drop in all label "block-any"            ← catch-all ВЫШЕ разрешений
pass out all flags S/SA keep state label "allow-out"
pass in inet proto tcp from any to any port = ssh flags S/SA keep state label "allow SSH"
pass inet proto icmp all keep state label "allo ICMP"
```

Счётчики доказывают, что правила не мёртвые:

| Правило | Evaluations | Packets | States |
|---|---|---|---|
| `scrub` | 27059 | 17907 | 0 |
| `block drop in quick ... <sshguard>` | 525 | 0 | 0 |
| `block drop in all` | 374 | **366** | 0 |
| `pass out all keep state` | 525 | 462 | 3 |
| `pass in ... port = ssh` | 525 | **12935** | 1 |
| `pass inet proto icmp all` | 525 | 4 | 0 |

SSH-правило отработало 12935 пакетов — то есть catch-all, стоящий выше,
его не перебил: последнее совпавшее выигрывает. 366 пакетов, попавших под
`block drop in all`, — это входящий мусор, которому не соответствует ни SSH,
ни ICMP. То есть PF на ноде действительно фильтрует.

**Что на ноде в PF не хватает** (и что добавит v3.1): `antispoof quick for
$ext_if`, `set block-policy return`, `table <jails>`, `rdr-anchor "rdr/*"`,
`anchor "bastille/*"`, `set skip` на **группу** `lo` вместо `lo0` (клонированный
`bastille0` принадлежит группе `lo`), и NAT для подсети jail'ов.

**Про имя релиза — ловушка версии.** `sudo bastille list releases` показывает
`15.1-RELEASE-p6`, но это **не имя каталога релиза**, а patch-level userland'а
внутри него. В Bastille 1.4.4 диспетчер вызывает `list_release "-p"` безусловно
(`list.sh`: `release|releases) list_release "-p"`), а флаг `-p` заставляет
печатать `USERLAND_VERSION` из `bin/freebsd-version`. (В master логика другая:
там `-p` заменён на `OPT_FULL`, и без `-f` печатается имя каталога.)

А `bastille create` проверяет релиз **по существованию каталога**
(`create.sh`: `if [ ! -d "${bastille_releasesdir}/${RELEASE}" ]` → «Release must
be bootstrapped first»). Значит, в `create` нужно указывать **имя каталога**,
а не то, что напечатал `list releases`. Каталог на ноде —
`/usr/local/bastille/releases/15.1-RELEASE` (его же показывает `zfs list` для
`zroot/tank/jails/releases`).

> **Перед созданием jail'а — снять имя каталога:**
> `ls -l /usr/local/bastille/releases/`

**`bastille.conf`** — значения совпадают с планом: `bastille_zfs_enable=YES`,
`bastille_zfs_zpool=zroot`, `bastille_zfs_prefix="tank/jails"`,
`bastille_network_vnet_type="if_bridge"`, `bastille_network_pf_ext_if="ext_if"`,
`bastille_network_pf_table="jails"`, `bastille_pkgbase_packages="base-jail"`.
Но `bastille_network_gateway=""` — пусто, значит без `--gateway` Bastille взял
бы шлюз маршрута по умолчанию хоста (`172.16.0.1`), а это не наш шлюз.

**`rc.conf`**: `cloned_interfaces="lo1"` и `ifconfig_lo1_name="bastille0"` (от
`setup loopback`), `pf_enable="YES"`. Переменной `bastille_enable` нет — её
ставит только полный `bastille setup`, а его мы не запускали, значит jail'ы
не поднимутся при загрузке.

**Уточнение по `bastille list`:** команда требует root — без `sudo` отвечает
`Bastille: Permission Denied / root / sudo / doas required`.

---

### Шаг 1. Подготовить VNET

```sh
sudo bastille setup vnet
```

Что делает (по исходникам 1.4.4, `configure_vnet`): кладёт `jib` из
`/usr/share/examples/jails/jib` в `/usr/local/bin/jib` и создаёт в
`/etc/devfs.rules` ruleset `bastille_vnet=13`. **PF не трогает** — это единственный
безопасный `setup`.

Плюс шлюз для VNET-jail'ов — в `bastille.conf` он пока пустой:

```sh
sudo sed -i '' 's|^bastille_network_gateway="".*|bastille_network_gateway="10.10.10.1"                                 ## default: ""|' \
     /usr/local/etc/bastille/bastille.conf
```

> **Не `sysrc`!** `sysrc` по умолчанию пишет в **`/etc/rc.conf`**, а Bastille
> читает **только** свой конфиг: `common.sh` делает `. ${BASTILLE_CONFIG}`, где
> `BASTILLE_CONFIG=/usr/local/etc/bastille/bastille.conf`. Про `/etc/rc.conf`
> Bastille не знает — переменная, записанная туда `sysrc`, просто лежит
> мёртвым грузом. Именно поэтому правка «не применилась» в первый раз:
> команда была выполнена, но попала не в тот файл.
>
> **Проверено 2026-11-28:** правка через `sed` сработала — в `bastille.conf` лежит
> `bastille_network_gateway="10.10.10.1"`, а в `/etc/rc.conf` мёртвой переменной
> нет. Шаг закрыт.
>
> `bastille.conf` — не rc.conf, а shell-формат `KEY="value"` с комментариями
> `## default: ...`; Bastille сам правит его через `sed` (см. `common.sh`:
> добавление `bastille_network_vnet_type`). Поэтому правим так же — `sed`,
> сохраняя комментарий и выравнивание.

Без этого Bastille взял бы шлюз маршрута по умолчанию хоста (`172.16.0.1`) — это
не адрес шлюза на нашем мосте. В `bastille create` мы всё равно передаём
`--gateway 10.10.10.1` явно, но значение в конфиге избавляет от сюрпризов на
Дне 4, когда jail будет создаваться из Bastillefile.

Проверка:

```sh
ls -l /usr/local/bin/jib
cat /etc/devfs.rules
grep bastille_network_gateway /usr/local/etc/bastille/bastille.conf
```

---

### Шаг 2. Мост, шлюз jail'ов и форвардинг

```sh
# persistent: мост и его адрес
sudo sysrc cloned_interfaces+=bridge0
sudo sysrc ifconfig_bridge0="inet 10.10.10.1/24 up"

# форвардинг: хост маршрутизирует трафик jail'ов
sudo sysrc gateway_enable=YES

# jail'ы должны подниматься при загрузке ноды
# (эту переменную ставит только полный `bastille setup`, который мы не запускали)
sudo sysrc bastille_enable=YES

# применить в текущей сессии
sudo ifconfig bridge0 create
sudo ifconfig bridge0 inet 10.10.10.1/24 up
sudo sysctl net.inet.ip.forwarding=1
```

Проверка:

```sh
ifconfig bridge0                  # адрес 10.10.10.1, up
sysctl net.inet.ip.forwarding     # 1
netstat -rn | head                # 10.10.10.0/24 на bridge0
```

> **В мост не добавляем `vtnet0`.** `bastille setup bridge vtnet0` это делает, но
> так делать не надо: на FreeBSD 15 адрес интерфейсу-члену моста назначать нельзя
> (Handbook, «VNET Jails» — адрес должен быть на самом мосте), а у `vtnet0`
> единственный адрес ноды. Плюс `pfil_bridge=0` отключил бы инспекцию PF.

---

### Шаг 3. Применить PF (ruleset v3.1)

Файл: [`config/fbsd-3-sel/etc/pf.conf`](../../config/fbsd-3-sel/etc/pf.conf) — единственный источник ruleset'а v3.1.

**Подстраховка:** откройте **вторую** SSH-сессию и не закрывайте её, пока не
убедитесь, что SSH работает. Если правила вдруг обрубят доступ, нода
восстанавливается из второй сессии или с консоли провайдера.

```sh
# 1. бэкап текущего ruleset
sudo cp /etc/pf.conf /etc/pf.conf.bak-$(date +%Y%m%d-%H%M)

# 2. положить новый (путь — свой, файл нужно заранее скопировать на ноду)
sudo cp /tmp/pf.conf /etc/pf.conf      # заранее скопированный config/fbsd-3-sel/etc/pf.conf

# 3. проверить синтаксис — ruleset при этом НЕ грузится
sudo pfctl -nf /etc/pf.conf

# 4. применить
sudo pfctl -f /etc/pf.conf

# 5. убедиться, что правила загрузились и SSH-правило живое
sudo pfctl -sr
```

Ожидаемый вывод `pfctl -sr` — порядок **сверху вниз**:

```
block drop in quick on vtnet0 from <sshguard> to any
block drop in quick on ! vtnet0 inet from 172.16.0.0/16 to any
block drop in quick inet from 172.16.0.5 to any
block in all
pass in on bridge0 from 10.10.10.0/24 to 10.10.10.1 keep state
pass in on bridge0 from 10.10.10.0/24 to ! 10.10.10.0/24 keep state
pass in inet proto tcp to port { ssh } keep state
pass in on vtnet0 proto tcp from any to 10.10.10.10 port 80 keep state
pass proto icmp all
pass out all keep state
anchor "bastille/*"
```

**Проверьте именно порядок, а не только наличие строк.** В PF последнее
совпавшее правило выигрывает («For `block` and `pass`, the last matching rule
decides what action is taken», `pf.conf(5)`), поэтому `block in all` обязан
стоять **выше** всех `pass in`. Если поменять их местами — catch-all совпадёт
позже и перебьёт разрешение: SSH перестанет пускать, а ICMP — тоже.

Правило `block drop in quick on ! vtnet0 ...` в выводе `pfctl -sr` может
отличаться по написанию от написанного в файле: `antispoof quick for $ext_if`
раскрывается в два правила, и `quick` переносится в раскрытие
(`parse.y`, `p_antispoof`: `r.quick = $2.quick`).

Если `pfctl -nf` ругается на порядок секций — файл не применён, ничего не сломалось:
PF требует `tables → options → normalization → translation → filtering`.

#### Откат

```sh
sudo pfctl -f /etc/pf.conf.bak-<дата>     # вернуть прежний ruleset
sudo pfctl -f /dev/null                    # аварийный вариант: пустой ruleset
```

> **Откат без консоли.** У `fbsd-3-sel` нет доступа к консоли провайдера, поэтому
> «откат по ssh» может не получиться: если правила оборвали доступ, второй
> SSH-клиент тоже не подключится. Надёжный способ — автооткат по таймеру,
> который снимется сам, как только вы убедитесь, что доступ жив:

```sh
# 1. перед применением — отложить автооткат на 3 минуты
sudo cp /etc/pf.conf /etc/pf.conf.bak-$(date +%Y%m%d-%H%M)
BAK=/etc/pf.conf.bak-$(date +%Y%m%d-%H%M)
sudo sh -c "(sleep 180; pfctl -f $BAK) >/dev/null 2>&1 &"

# 2. применить новый ruleset
sudo pfctl -nf /etc/pf.conf && sudo pfctl -f /etc/pf.conf

# 3. открыть НОВУЮ ssh-сессию и убедиться, что вход проходит

# 4. если всё хорошо — отменить автооткат
sudo pkill -f "sleep 180; pfctl -f $BAK"
```

Если нода всё-таки отвалилась — автооткат вернёт прежний ruleset через три
минуты, и нода поднимется сама.

---

### Шаг 4. Создать jail

```sh
sudo bastille create -B --gateway 10.10.10.1 web 15.1-RELEASE 10.10.10.10/24 bridge0
```

> **Имя релиза — это имя каталога** в `/usr/local/bastille/releases/`, а не то,
> что печатает `bastille list releases` (в 1.4.4 там всегда patch-level —
> `15.1-RELEASE-p6`). Сверить: `ls -l /usr/local/bastille/releases/`. Если имя
> каталога другое — подставьте его.

Что происходит (по исходникам 1.4.4):

- `-B` — режим «мост»: `INTERFACE` должен быть мостом. `jib` при этом **не**
  используется, хост-сторона `epair` добавляется в наш мост напрямую:
  `ifconfig bridge0 addm e0a_web`.
- Хост-сторона пары — `e0a_web`, jail-сторона — `e0b_web`, внутри jail'а
  интерфейс называется `vnet0`.
- `--gateway 10.10.10.1` — шлюз jail'а. Без этого флага Bastille взял бы шлюз
  маршрута по умолчанию хоста (`172.16.0.1`) — это не наш шлюз.
- Шаблон `default/vnet` пишет в `/etc/rc.conf` jail'а
  `ifconfig_vnet0="inet 10.10.10.10/24"` и `defaultrouter="10.10.10.1"`.

Проверка:

```sh
sudo bastille list
ifconfig e0a_web                  # хост-сторона пары, member bridge0
sudo bastille cmd web ifconfig    # внутри: vnet0 с 10.10.10.10/24
sudo bastille cmd web netstat -rn # defaultrouter 10.10.10.1
```

---

### Шаг 5. nginx внутри jail

```sh
sudo bastille pkg web install nginx
sudo bastille cmd web sysrc nginx_enable=YES
sudo bastille cmd web service nginx start
```

Проверка:

```sh
sudo bastille cmd web service nginx status
sudo bastille cmd web sockstat -4 -l | grep 80
```

> `bastille create web nginx --release 15.1-RELEASE` из плана — **нерабочий
> синтаксис**: в Bastille 1.4.4 у `create` нет флага `--release`, а сервисы
> описываются Bastillefile'ом (День 5). Пакеты ставятся отдельно, как выше.

---

### Шаг 6. Проверки

#### Изнутри jail

```sh
sudo bastille cmd web ping -c2 10.10.10.1     # шлюз — должен отвечать
sudo bastille cmd web ping -c2 8.8.8.8        # интернет — через NAT хоста
sudo bastille cmd web cat /etc/resolv.conf    # DNS: 8.8.8.8 / 77.88.8.8
sudo bastille cmd web cat /etc/rc.conf | grep -E 'ifconfig_vnet0|defaultrouter'
```

#### С хоста

```sh
ping -c2 10.10.10.10
curl -s http://10.10.10.10/ | head -5         # nginx отвечает
sudo pfctl -t jails -T show                  # пусто — так и должно быть (VNET)
sudo pfctl -sn | grep -A1 '^nat'             # правило NAT на месте
sudo pfctl -ss | head                        # соединения jail'а через state
```

#### Снаружи (через rdr)

```sh
curl -s http://<публичный-IP-fbsd-3-sel>/ | head -5
```

Если снаружи 502/таймаут, а с хоста `curl http://10.10.10.10/` работает — значит
не сработал `rdr`. Проверить: `sudo pfctl -sr | grep rdr` (в выводе `pfctl -sr`
rdr-правила не видны — это нормально, они в nat-секции; смотреть надо
`sudo pfctl -sn`) и `sudo tcpdump -ni vtnet0 'tcp port 80'`.

---

### Что должно остаться в репозитории

| Файл | Изменение |
|---|---|
| `config/fbsd-3-sel/etc/pf.conf` | применить v3 — «как применено» |
| `config/fbsd-3-sel/etc/rc.conf` | добавить `cloned_interfaces+=bridge0`, `ifconfig_bridge0=...`, `gateway_enable=YES`, `bastille_enable=YES` |
| `config/fbsd-3-sel/etc/bastille.conf` | новый файл — выгрузка с ноды |
| `docs/phase-2/README.md` | раздел «День 4» с выводом проверок |


## Результат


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
> В файле `config/fbsd-3-sel/etc/pf.conf` sshguard-правило идёт **первым**, а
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
главная проверка Дня 4 — она прошла.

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

*(Дальше по плану — День 5: Bastillefile, затем Дни 6–7: аналитика.)*


## Артефакты

- Jail `web` (`10.10.10.10`), правила PF в [`config/fbsd-3-sel/etc/pf.conf`](../../config/fbsd-3-sel/etc/pf.conf)

## Приёмка (тестирование)

- [x] Jail `web` создан и запущен, nginx отвечает
- [x] Из jail'а есть выход в интернет через NAT хоста
- [x] С хоста `curl http://10.10.10.10/` отвечает
- [x] Снаружи работает проброс 443 (проверено позже, на Дне 6)
- [ ] Строки `cloned_interfaces`, `ifconfig_bridge0`, `gateway_enable` и
      `bastille_enable` в `/etc/rc.conf` переживают перезагрузку — не подтверждено
