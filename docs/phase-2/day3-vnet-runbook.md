# День 3 Фазы 2 — runbook: первый jail с VNET

**Цель:** поднять на `fbsd-3-sel` (172.16.0.5) первый jail с VNET, с выходом в
интернет через NAT хоста и пробросом 80/tcp снаружи.

**Схема сети** (разбор — в [`03-vnet-and-network.md`](./03-vnet-and-network.md)):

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

## Шаг 0. Установить фактическое состояние PF (только чтение)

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

### 0.1. Команды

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

### 0.2. Как это читать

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

### 0.3. Прочее состояние ноды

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

### 0.4. Что прислать

Вывод: `pfctl -s rulesets`, `pfctl -si`, `pfctl -sr -v`, `pfctl -sn`,
`cat /etc/pf.conf`, `bastille version`, `bastille list releases`,
`cat /usr/local/etc/bastille/bastille.conf`, `cat /etc/rc.conf`.

Дальше идём по фактическому состоянию, а не по предположению.

### 0.5. Результат съёмки 2026-11-06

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

## Шаг 1. Подготовить VNET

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

## Шаг 2. Мост, шлюз jail'ов и форвардинг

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

## Шаг 3. Применить PF (ruleset v3.1)

Файл: [`pf-ruleset-jails.conf`](./pf-ruleset-jails.conf).

**Подстраховка:** откройте **вторую** SSH-сессию и не закрывайте её, пока не
убедитесь, что SSH работает. Если правила вдруг обрубят доступ, нода
восстанавливается из второй сессии или с консоли провайдера.

```sh
# 1. бэкап текущего ruleset
sudo cp /etc/pf.conf /etc/pf.conf.bak-$(date +%Y%m%d-%H%M)

# 2. положить новый (путь — свой, файл нужно заранее скопировать на ноду)
sudo cp ~/pf-ruleset-jails.conf /etc/pf.conf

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

### Откат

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

## Шаг 4. Создать jail

```sh
sudo bastille create -B web 15.1-RELEASE 10.10.10.10/24 bridge0 --gateway 10.10.10.1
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

## Шаг 5. nginx внутри jail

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
> описываются Bastillefile'ом (День 4). Пакеты ставятся отдельно, как выше.

---

## Шаг 6. Проверки

### Изнутри jail

```sh
sudo bastille cmd web ping -c2 10.10.10.1     # шлюз — должен отвечать
sudo bastille cmd web ping -c2 8.8.8.8        # интернет — через NAT хоста
sudo bastille cmd web cat /etc/resolv.conf    # DNS: 8.8.8.8 / 77.88.8.8
sudo bastille cmd web cat /etc/rc.conf | grep -E 'ifconfig_vnet0|defaultrouter'
```

### С хоста

```sh
ping -c2 10.10.10.10
curl -s http://10.10.10.10/ | head -5         # nginx отвечает
sudo pfctl -t jails -T show                  # пусто — так и должно быть (VNET)
sudo pfctl -sn | grep -A1 '^nat'             # правило NAT на месте
sudo pfctl -ss | head                        # соединения jail'а через state
```

### Снаружи (через rdr)

```sh
curl -s http://<публичный-IP-fbsd-3-sel>/ | head -5
```

Если снаружи 502/таймаут, а с хоста `curl http://10.10.10.10/` работает — значит
не сработал `rdr`. Проверить: `sudo pfctl -sr | grep rdr` (в выводе `pfctl -sr`
rdr-правила не видны — это нормально, они в nat-секции; смотреть надо
`sudo pfctl -sn`) и `sudo tcpdump -ni vtnet0 'tcp port 80'`.

---

## Что должно остаться в репозитории

| Файл | Изменение |
|---|---|
| `config/fbsd-3-sel/etc/pf.conf` | применить v3 — «как применено» |
| `config/fbsd-3-sel/etc/rc.conf` | добавить `cloned_interfaces+=bridge0`, `ifconfig_bridge0=...`, `gateway_enable=YES`, `bastille_enable=YES` |
| `config/fbsd-3-sel/etc/bastille.conf` | новый файл — выгрузка с ноды |
| `docs/phase-2/phase-2-report.md` | раздел «День 3» с выводом проверок |
