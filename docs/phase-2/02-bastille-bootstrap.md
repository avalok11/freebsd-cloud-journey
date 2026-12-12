# День 2 — Bastille: установка и bootstrap

**Дата:** 2026-11-05 · **Статус:** выполнен

## Контекст

Ставим менеджер jail'ов и готовим инфраструктуру под них: ZFS-датасет
`tank/jails`, релиз FreeBSD через pkgbase, клонированный loopback.

Технологии дня: Bastille 1.4.4, pkgbase на FreeBSD 15, ZFS, `jail(2)`,
`devfs.rules`.


**Цель:** понимать, что именно jail изолирует и что не изолирует — чтобы не строить
безопасность на «jail же вроде как в песочнице».

**Ключевой тезис.** Jail — это **не процесс и не программа, а объект состояния ядра**.
Ядро FreeBSD знает про jail'ы на первом уровне: у каждого свой сетевой стек, своя
таблица IPC, свои учётные данные, свой набор sysctl. Docker собирает похожую
изоляцию из namespace'ов Linux, а jail — это примитив в самом ядре, написанный под
TrustedBSD и отдельно аудированный.

### Что изолирует jail

| Подсистема | Изолирована | Комментарий |
|---|---|---|
| Сетевой стек | ✅ (при VNET) | Свои интерфейсы, маршруты, правила firewall, свой loopback |
| IPC | ✅ | Свои очереди сообщений, семафоры, shared memory |
| Учётные данные | ✅ | Свой uid/gid, группы, `securelevel`, capabilities |
| Таблица файловых дескрипторов | ✅ | Свои fd, не видны процессам хоста |
| `sysctl` | ✅ | Своё поддерево параметров ядра |
| Routing table | ✅ (при VNET) | Своя таблица маршрутизации |
| Устройства | ⚠️ частично | Управляется через `devfs.rules`, jail'у открывают только нужное |
| Файловая система | ❌ | Это **chroot**, а не отдельная ФС. Jail ограничен правами на каталог |
| **Ядро** | ❌ | Общее с хостом. Эксплойт ядра = выход из jail |

Последняя строка — главное. Jail и Docker **в одном классе по риску выхода**: оба
делят ядро с хостом. Разница в том, что jail — примитив, спроектированный и
проверяемый как таковой, а namespace'ы Linux собираются из универсальных
механизмов, не спроектированных специально для изоляции.

### Как это работает технически

Создание jail'а — три системных вызова:

```
jail_set(2)      # создать jail, получить jid
jail_get(2)      # получить параметры существующего jail'а
jail_attach(2)   # ввести процесс в jail
```

Процесс входит в jail через `jail_attach(2)` — после этого он принадлежит jail'у
на уровне ядра, и ограничения применяются к каждому его syscall'у, а не
проверяются «на входе».

Управление снаружи:

```sh
jls                    # список jail'ов: jid, path, IP, статус
jexec <jid> <cmd>      # выполнить команду внутри jail'а
```

#### Вложенные jail'ы

Поддерживаются: jail внутри jail'а. Параметр `jail` в `jail.conf` задаёт родителя.
Для нас это пока не актуально, но механизм полезен, когда один jail'у нужно
изолировать от соседа — без отдельной VM.

#### Видимость процессов

По умолчанию процесс хоста **видит** все процессы jail'ов, а процесс jail'а —
только свои. Управляется параметрами:

```sh
sysctl security.bsd.see_jail_proc=1     # хост видит процессы jail'ов
sysctl security.bsd.see_jail_sysctl=1   # хост видит sysctl jail'ов
```

Обе переменные читаются **изнутри** jail'а и регулируют, что этот jail видит
снаружи. Для нашей задачи (сервисный доступ, администрирование) оставляем как есть,
но знать полезно: если Jail'у не нужно видеть хост — можно закрыть.

### Сравнение с Linux

| Свойство | FreeBSD jail | Docker (runc) | LXC |
|---|---|---|---|
| Уровень в ядре | Первоклассный примитив | namespace'ы (UTS, IPC, mount, PID, net, user) | те же namespace'ы + cgroups |
| Файловая система | chroot | overlayfs поверх образа | chroot/примонтированный каталог |
| Сеть | VNET — свой стек ядра | bridge/veth, изоляция на сетевом уровне | veth |
| Снапшот состояния | ZFS-снапшот датасета — мгновенно | `docker commit` — копирование слоёв | снапшот ФС — медленно |
| Провен аудитом | Да (TrustedBSD) | Нет, namespaces — универсальный механизм | Нет |
| Ресурсные лимиты | `rctl` (rlimit + cpuset) | cgroups v2 | cgroups |
| Выход через баг в ядре | Возможен | Возможен | Возможен |
| Выход через баг в рантайме | Нет (рантайма нет) | Нет | Нет |

Ключевое отличие, которое важно для нас: **у jail'а нет рантайма**. Нет ни
`runc`, ни `containerd`, ни shim-процессов. Jail — это ядро и данные. Отсюда
следствия: запуск jail'а занимает десятки миллисекунд (создать датасет + войти в
jail), а «образ» — это ZFS-датасет, а не tarball слоёв.

#### Чего jails не умеют (а Docker умеет)

- Готовых образов в реестре нет — образ jail'а собирается на месте
- Нет автоматической оркестрации и декларативных манифестов из коробки (Bastille
  это частично закрывает)
- `docker run` одной командой не существует — есть `bastille create`

### Практика: посмотреть на jail

```sh
# список jail'ов
jls

# параметры конкретного jail'а
jls -v

# sysctl, доступные внутри jail'а
jexec <jid> sysctl -a

# параметры ядра про саму возможность jail'ов
sysctl kern.features.jail
```

### Вывод

Jail'ы — нативная изоляция FreeBSD: дёшево, быстро, без слоёв пользовательского
пространства, с бесплатными снапшотами от ZFS. Цена — общий с ядром хост и
отсутствие готовых образов. Для наших сценариев (веб-сервисы, изолированные
приложения на одном хосте) это ровно то, что нужно, и именно поэтому мы выбрали
Bastille, а не Docker.

Дальше: [VNET](./03-vnet-jail.md) — как изолируется сеть, и
[ZFS + jails](./09-zfs-and-jails.md) — зачем jail'у ZFS.



**Цель:** понять модель Bastille — что он делает поверх примитива jail, чем отличается
от iocage и pot, и почему для FreeBSD 15 нужен другой bootstrap.

**Ключевой тезис.** Bastille — **не** реализация изоляции. Он ничего не знает про
`jail(2)`. Bastille — это менеджер, который превращает jail'ы в **ZFS-датасеты** и
управляет ими декларативно. Вся изоляция — в ядре FreeBSD, всё удобство и
шаблонизация — в Bastille.

### Модель: release → jail

```
bastille bootstrap 15.1-RELEASE
        │
        └──▶ zroot/tank/jails/releases/15.1-RELEASE/   ← «релиз», эталон
                    │
                    ├──▶ zroot/tank/jails/web/            ← jail (thin)
                    ├──▶ zroot/tank/jails/db/             ← jail (thin)
                    └──▶ zroot/tank/jails/api/            ← jail (thin)
```

Jail'ы — **потомки** датасета релиза. Отсюда бесплатные снапшоты и клоны: это
обычные операции ZFS над датасетами.

> **Кто что создаёт** (проверено по исходникам Bastille 1.4.4):
>
> | Команда | Что делает |
> |---|---|
> | `bastille setup storage` | **только** пишет в `bastille.conf` `bastille_zfs_enable=YES` и `bastille_zfs_zpool`. Датасеты **не создаёт** |
> | `bastille setup loopback` | клонирует `lo1`, переименовывает в `bastille0`, пишет в `rc.conf` `cloned_interfaces+=lo1` и `ifconfig_lo1_name="bastille0"` |
> | `bastille setup vnet` | **безопасен**: кладёт `jib` из `/usr/share/examples/jails/jib` в `/usr/local/bin/jib` и пишет `/etc/devfs.rules` с `bastille_vnet=13`. PF не трогает |
> | `bastille setup bridge <if>` | создаёт мост `<if>bridge` и **добавляет в него физический интерфейс `<if>`** (`ifconfig <if>bridge addm <if> up`), ставит `net.inet.ip.forwarding=1` и `net.link.bridge.pfil_{bridge,onlyip,member}=0`, пишет в `rc.conf` `cloned_interfaces+=bridge0`, `ifconfig_bridge0_name="<if>bridge"`, `ifconfig_<if>bridge="addm <if> up"`. Адрес на мост **не** вешает |
> | `bastille bootstrap` | **создаёт всё дерево датасетов**: `${zpool}/${prefix}` (монтируется в `/usr/local/bastille`), `.../jails`, `.../releases`, `.../logs`, `.../templates`, `.../backups`, `.../cache` |
> | `bastille create` | создаёт датасет конкретного jail'а: `${zpool}/${prefix}/jails/<имя>` и `.../root` |
>
> Отсюда важное следствие: `bastille_zfs_enable` и `bastille_zfs_zpool` должны быть
> выставлены **до** `bootstrap` — иначе он создаст дерево датасетов по умолчанию
> (`zroot/bastille/...`), а не там, где мы решили.
>
> **А вот `setup bridge` мы не запускаем** — и это не каприте, а следствие трёх
> вещей: (1) он добавляет физический интерфейс в мост, а на FreeBSD 15 адрес
> интерфейсу-члену моста назначать уже нельзя — Handbook, «VNET Jails»: адрес
> должен быть на самом мосте; (2) у нашего `vtnet0` — единственный адрес ноды,
> и потерять связь с Selectel-сетью нельзя; (3) `pfil_bridge=0` отключает
> инспекцию bridged-трафика, и трафик jail'а, идущий через мост, ушёл бы мимо PF.
> Мост мы создаём сами — см. [VNET](./03-vnet-jail.md).

#### Три типа jail'ов

| Тип | Флаг | Что внутри | Когда брать |
|---|---|---|---|
| **Thin** | по умолчанию | симлинки на файлы релиза | большинство сервисов: быстро, мало места, общий базовый слой |
| **Thick** | `-T` / `--thick` | полная копия релиза | сервис, который ставит пакеты поверх базовой системы и не должен зависеть от общего релиза |
| **Clone** | `-C` / `--clone` | `zfs clone` релиза | эксперименты: клон уничтожается без следа |

**Важное следствие для FreeBSD 15.** В 15.x базовая система управляется через
`pkgbase` — то есть сама FreeBSD теперь «пакетируется». Тонкие jail'ы, которые
симлинками ссылаются на общий релиз, с этой моделью плохо совмещаются: обновление
релиза меняет их всех разом. Поэтому:

```sh
# для FreeBSD 15.x — pkgbase-вариант
bastille bootstrap --pkgbase 15.1-RELEASE

# для FreeBSD 14.x — классический вариант
bastille bootstrap 15.1-RELEASE update
```

Подробности — в [FreeBSD Handbook, Bastille updates](https://www.freebsdhandbook.com/bastille-updates/):
для тонких jail'ов обновляется общий bootstrapped-релиз, для толстых — сам jail.

### Bastillefile: шаблон сервиса

Обычный `bastille create` — это разовая команда. **Bastillefile** — файл,
описывающий сервис целиком, из которого jail настраивается воспроизводимо.

> **Формат важнее, чем кажется.** Bastillefile в Bastille — **не TOML-манифест**.
> Проверено по исходникам: ни в 1.4.4, ни в master нет ни парсера TOML, ни флага
> `-f` у `bastille create`. Bastillefile — это **файл шаблона** со списком команд,
> и применяется он через `bastille template`.

Механика (`usr/local/share/bastille/template.sh`): каждая строка файла
превращается в вызов `bastille <команда> <jail> <аргументы>`. Пустые строки и
строки с `#` отбрасываются, `\` в конце строки — перенос строки.

```
# типовой веб-сервис: nginx в VNET-jail
PKG nginx
SERVICE nginx on
LIMITS add memoryuse 512M
```

Шаблоны лежат в `${bastille_templatesdir}` = `/usr/local/bastille/templates`,
применение — `bastille template <jail> <путь-к-шаблону>`, jail должен быть
запущен. Полный список команд — в [`04-bastillefile.md`](./04-bastillefile.md).

Значение: **один и тот же шаблон работает на arm64 и amd64** — настройка сервиса
не зависит от архитектуры, меняется только пакет в разделе `packages`. Это ровно
то, что мы проверяем на Дне 8.

### Конфигурация: bastille.conf

Глобальные настройки лежат в `/usr/local/etc/bastille/bastille.conf`. Имена параметров
менялись между версиями, поэтому **точные дефолты смотрим на самой ноде**:

```sh
grep -E '^bastille_(zfs_|prefix|jailsdir|releasesdir|network_|pf_)' \
     /usr/local/etc/bastille/bastille.conf
```

Ключевые параметры, которые нам нужно поменять (актуальные имена, FreeBSD 15.1,
Bastille 1.4.x):

| Параметр | Значение по умолчанию | Что делает | Что ставим |
|---|---|---|---|
| `bastille_zfs_enable` | **`NO`** | включает ли ZFS-поддержку | **`YES`** — иначе jail'ы не будут датасетами и не получат снапшотов |
| `bastille_zfs_zpool` | пусто | имя пула | `zroot` |
| `bastille_zfs_prefix` | `bastille` | датасет **без имени пула** | `tank/jails` |
| `bastille_prefix` | `/usr/local/bastille` | префикс и точка монтирования датасета | оставляем |
| `bastille_network_loopback` | `bastille0` | имя клонированного loopback-интерфейса для jail'ов | оставляем |
| `bastille_network_pf_ext_if` | `ext_if` | имя **переменной** ext_if в pf.conf | `ext_if` — у нас уже есть такая переменная |
| `bastille_network_pf_table` | `jails` | имя PF-таблицы с адресами jail'ов | оставляем — но для VNET-jail'ов она всё равно пуста, см. ниже |
| `bastille_network_gateway` | пусто | шлюз для VNET-jail'ов. Без него Bastille берёт шлюз маршрута по умолчанию хоста (`172.16.0.1`) — это не наш шлюз | **`10.10.10.1`** — адрес на мосте `bridge0` |
| `bastille_network_vnet_type` | `if_bridge` | тип VNET: мост или netgraph | `if_bridge` |
| `bastille_pkgbase_packages` | `base-jail` | набор pkgbase-пакетов для bootstrap | оставляем |
| `bastille_zfs_options` | `-o compress=on -o atime=off` | свойства создаваемых датасетов | оставляем — совпадает с нашими |

**Два важных следствия.**

Первое: `bastille_zfs_enable` по умолчанию **`NO`**. Если это не переключить,
Bastille создаст jail'ы как обычные каталоги на UFS, и вся история про ZFS-снапшоты
не работает. Это не «должно работать из коробки» — это настройка.

Второе: `bastille_zfs_prefix` — **датасет без имени пула**, пул задаётся отдельно
через `bastille_zfs_zpool`. Отсюда `zroot` + `tank/jails` = `zroot/tank/jails`.

При этом `bastille_prefix` — это **точка монтирования** датасета: Bastille смонтирует
`zroot/tank/jails` в `/usr/local/bastille`, а сами jail'ы будут жить в
`${bastille_prefix}/jails`. То есть в ZFS-дереве получится `zroot/tank/jails/jails/<имя>`.
Это некрасиво, но безвредно; главное — знать, куда смотреть. Если путь раздражает,
можно задать `bastille_zfs_prefix="tank"` и получить jail'ы прямо в `zroot/tank/jails/`,
но тогда Bastille начнёт работать с уже существующим датасетом `zroot/tank`, который
несёт наши данные и логи, — риск выше. **Решение: отдельный датасет `tank/jails`,
двойное «jails» в пути принимаем.**

#### `bastille setup`

Отдельная команда, готовит хост под работу Bastille:

```sh
bastille setup              # всё сразу — НЕЛЬЗЯ
bastille setup storage      # только хранилище — безопасно
bastille setup loopback     # только loopback-интерфейс — безопасно
bastille setup vnet         # только jib и devfs.rules — безопасно
bastille setup firewall     # только PF — НЕЛЬЗЯ
bastille setup bridge <if>  # мост — см. ниже, у нас не используется
```

Безопасны ровно три: `storage`, `loopback`, `vnet`. Остальные либо переписывают
наш `pf.conf` (`firewall`), либо кладут физический интерфейс в мост (`bridge`).

##### Опасность: `bastille setup firewall` переписывает наш `pf.conf`

> **Проверено по исходникам Bastille 1.4.4** (`usr/local/share/bastille/setup.sh`,
> функция `configure_pf`). Раньше здесь было написано, что Bastille трогает
> `/etc/pf.conf` только если его ещё нет. **Это неверно**, и ошибка опасная.

Поведение `configure_pf` на **существующем** `/etc/pf.conf`, который не создан
Bastille:

```sh
sed -i '' "1i\
## Bastille firewall configuration - start\
ext_if="$ext_if"\
\
set block-policy return\
scrub in on \$ext_if all fragment reassemble\
set skip on lo\
\
table <jails> persist\
nat on \$ext_if from <jails> to any -> (\$ext_if:0)\
rdr-anchor "rdr/*"\
\
block in all\
pass out quick keep state\
antispoof for \$ext_if\
\
anchor "bastille/*"\
pass in proto tcp from any to any port ssh flags S/SA keep state\
## Bastille firewall configuration - end
"
```

То есть Bastille **вставляет свой блок в начало** файла. А в нём — `block in all`.

**Что это значит на самом деле.** Раньше здесь было написано, что блок Bastille
со своим `block in all` «обрубает SSH». Это верно только при неверной семантике
«первое совпадение решает». Настоящая семантика PF — **последнее совпавшее
правило выигрывает** («For `block` and `pass`, the last matching rule decides
what action is taken», `pf.conf(5)`, раздел PACKET FILTERING; OpenBSD PF FAQ:
«The last matching rule wins»). С нашим порядком правил (`block in all` выше
разрешений) получается:

- `block in all` из блока Bastille окажется **выше** наших правил, и наши
  разрешения (стоящие ниже) его перебьют — SSH продолжит работать;
- но `pass out quick keep state` из блока Bastille окажется **выше** всего
  нашего ruleset'а и, будучи `quick`, станет терминальным для исходящего
  трафика: наши правила ниже для исходящих пакетов разбираться не будут;
- `set block-policy return` из блока Bastille — это **опция**, а не правило:
  она действует на весь ruleset, и наше значение её не переопределяет;
- `scrub`, NAT, `table <jails>`, `rdr-anchor` и `anchor "bastille/*"`
  продублируются. Для трансляции действует «первое совпадение»
  (`pf.conf(5)`, раздел TRANSLATION), поэтому при двух NAT-правилах на одну
  подсеть решает то, что стоит выше;
- `set skip on lo` из блока Bastille и наш `set skip on lo` конфликтом **не**
  являются: флаги skip накапливаются, а не перезатираются (pfctl сбрасывает их
  целиком перед каждой загрузкой ruleset'а и применяет заново из файла).

Итог: `bastille setup firewall` не «обрубает SSH», но **молча превращает наш
ruleset в гибрид**: часть политики дублируется, часть выключается, а файл в
репозитории перестаёт соответствовать ноде — а у нас инвариант «`config/` —
как применено». Поэтому не запускаем.

Отдельно: голый `bastille setup` (без опций) вызывает `configure_pf` наравне с
`configure_storage` и `configure_loopback_interface`, поэтому **и он запускать
нельзя**.

**Что делаем вместо.** Нужен `bastille setup storage` и `bastille setup loopback`
(безопасны), а PF сводим **вручную** — в Фазе 2, День 3, в тот же
`pf-ruleset.conf`. Блок Bastille показывает, что именно он ожидает увидеть:

```pf
table <jails> persist
nat on $ext_if from <jails> to any -> ($ext_if:0)
rdr-anchor "rdr/*"
anchor "bastille/*"
```

и `set skip on lo` вместо `set skip on $lo_if` — клонированный loopback
`bastille0` принадлежит группе `lo`, и без этого трафик jail'ов попадёт под
наши правила. Заметь: в блоке Bastille `set skip on lo` уже есть — то есть
наша правка совпадает с тем, что Bastille считает правильным.

**Порядок применения:** `bastille setup storage` → `bastille setup loopback` →
`bastille setup vnet` → наш ruleset через `pfctl -f`. Команду `bastille setup firewall`
на `fbsd-3-sel` не запускаем никогда.

**Осторожно: таблица `<jails>` для VNET-jail'ов остаётся пустой.** В `start.sh`
(исходники 1.4.4) добавление адреса jail'а в таблицу обёрнуто в проверку
`if [ "$(bastille config ${jail} get vnet)" != 'enabled' ]` — то есть только для
jail'ов **без** VNET. Поэтому `nat on $ext_if from <jails> to any -> ($ext_if:0)`
из блока Bastille для нашего VNET-jail'а **не сработает**: NAT у нас сделан по
подсети `10.10.10.0/24`. Таблицу `<jails>` мы в ruleset оставляем — Bastille
проверяет её наличие, — но наполняться она будет только для jail'ов без VNET.

### Сетевой слой: скрипт jib

Bastille не реализует VNET сам — этим занимается **jib** (Jail Isolate Bridge).
Он создаёт `epair`-пару, поднимает интерфейсы и добавляет хост-сторону в мост.

Но `jib` работает **только в режиме `-V` (стандартный VNET)**: там он сам создаёт
мост `<if>bridge` и добавляет в него физический интерфейс — ровно то, чего мы
решили избегать. В режиме `-B` (мост) `jib` не вызывается вовсе: хост-сторона
`epair` добавляется в готовый мост напрямую (`ifconfig <bridge> addm <epair>`),
а параметры сети попадают в jail через шаблон `default/vnet` — он пишет в
`/etc/rc.conf` jail'а `ifconfig_vnet0="inet <ip>"` и `defaultrouter="<шлюз>"`.

Мы идём по второму пути: мост `bridge0` создаём сами, без физического интерфейса
внутри. Подробности — в [VNET](./03-vnet-jail.md).

### Лимиты ресурсов: bastille limits

Для наших 1 ГБ RAM это важно:

```sh
bastille limits web add memoryuse 512M    # память jail'а
bastille limits web add cpu 0             # один CPU
```

> **Синтаксис изменился.** Форма `bastille limits web 512M 1` — от более ранней
> версии Bastille. В 1.4.4 синтаксис `bastille limits TARGET add OPTION VALUE`,
> где OPTION — имя rctl-правила (`memoryuse`, `cpu`, `nproc` и т. п.). Старая
> форма завершается ошибкой rctl на несуществующей опции.

Под капотом — `rctl(8)` (rlimit) и `cpuset(1)`. Это даёт jail'у жёсткий потолок
памяти: переборщивший процесс убьётся по `RLIMIT_AS`, а не утащит хост в OOM.
На стенде с 1 ГБ это не украшение, а необходимость.

### Bastille против iocage и pot

| | **Bastille** | **iocage** | **pot** |
|---|---|---|---|
| Язык | Bash | Python | shell + шаблоны |
| Модель | ZFS-датасеты, декларативный TOML | jail.conf + параметры | структура каталогов + шаблоны |
| Шаблоны | Bastillefile | `iocage import` | `pot` templates |
| Формат конфига | один TOML на сервис | плоский `jail.conf` | разрозненные каталоги |
| Сеть | VNET через `jib` | VNET через epair + bridge | VNET свой |
| Лимиты | `bastille limits` (rctl) | rctl | rctl |
| Слабое место | требует ZFS | слабая шаблонизация | слабая шаблонизация |

Выбор Bastille — за **шаблонизацию**: один TOML-файл на сервис, одинаково
применимый на arm64 и amd64, и нативная опора на ZFS. Для нашей цели «один
Bastillefile работает на обеих архитектурах» это ровно то, что нужно.

### Практика: полезные команды

```sh
bastille setup storage               # подготовить хранилище
bastille setup loopback              # подготовить loopback-интерфейс
bastille setup vnet                  # подготовить jib и devfs.rules
bastille bootstrap --pkgbase 15.1-RELEASE
bastille list                       # что есть: jail'ы, релизы, шаблоны
bastille create -f Bastillefile    # создать jail из файла
bastille start web / stop web / restart web
bastille cmd web sh                # команда внутри jail'а
bastille zfs web snapshot before-change
bastille clone web web-clone
bastille destroy web-clone
bastille zfs web snapshot          # ZFS-операции над датасетом jail'а
bastille limits web 512M 1          # лимиты памяти и процессов
```

Дальше: [VNET](./03-vnet-jail.md) — как jail получает сеть, и
[ZFS + jails](./09-zfs-and-jails.md) — почему снапшоты бесплатны.


## Шаги


**Нода:** fbsd-3-sel (стала master'ом: ZFS, репликация, jails, Bastille, bhyve)

### Установка

```sh
sudo pkg install -y bastille
```

Актуальная на момент установки версия — **1.4.4**.

### `bastille.conf`

Файл создаётся автоматически: при первом запуске любой команды `bastille`
срабатывает `bastille_conf_check`, который копирует
`bastille.conf.sample` в `bastille.conf`. Дальше — три параметра:

```sh
sudo sysrc -f /usr/local/etc/bastille/bastille.conf \
  bastille_zfs_enable=YES \
  bastille_zfs_zpool=zroot \
  bastille_zfs_prefix=tank/jails
```

`bastille_zfs_enable` по умолчанию **`NO`** — без него jail'ы создавались бы
просто каталогами на UFS, и вся история со снапшотами ZFS не работала бы.

`bastille_zfs_prefix` — датасет **без имени пула**, пул задаётся отдельно. Плюс
Bastille добавляет к префиксу `/jails/<имя>` сам, поэтому при `tank/jails` jail'ы
лежат в `zroot/tank/jails/jails/<имя>`. Двойное «jails» — осознанный размен:
Bastille получает отдельный датасет вместо `zroot/tank`, где живёт наша
реплицируемая дата. Альтернатива `bastille_zfs_prefix="tank"` дала бы jail'ы
прямо в `zroot/tank/jails/`, но заставила бы Bastille работать с датасетом,
который несёт наши данные.

### `setup`: только два пункта

```sh
sudo bastille setup storage
sudo bastille setup loopback
```

**Кто что создаёт** (проверено по исходникам Bastille 1.4.4):

| Команда | Что делает |
|---|---|
| `bastille setup storage` | **только** пишет в `bastille.conf` `bastille_zfs_enable=YES` и `bastille_zfs_zpool`. Датасеты **не создаёт** |
| `bastille setup loopback` | клонирует `lo1`, переименовывает в `bastille0`, пишет в `rc.conf` `cloned_interfaces+=lo1` и `ifconfig_lo1_name="bastille0"` |
| `bastille bootstrap` | **создаёт всё дерево датасетов**: `${zpool}/${prefix}` (монтируется в `/usr/local/bastille`), `.../jails`, `.../releases`, `.../logs`, `.../templates`, `.../backups`, `.../cache` |
| `bastille create` | создаёт датасет конкретного jail'а: `${zpool}/${prefix}/jails/<имя>` и `.../root` |

Отсюда порядок: `bastille_zfs_enable` и `bastille_zfs_zpool` должны быть
выставлены **до** `bootstrap` — иначе дерево создастся по умолчанию
(`zroot/bastille/...`), а не там, где мы решили.

### Bootstrap через pkgbase

В FreeBSD 15 базовая система управляется через `pkgbase`, поэтому тонкие jail'ы
собираются так:

```sh
sudo bastille bootstrap --pkgbase 15.1-RELEASE
```

Bastille использует **собственный** repo-конфиг для pkgbase, так что ветка
(`latest`/`quarterly`) в системном `pkg` не важна; установка неинтерактивная
(`ASSUME_ALWAYS_YES`). Имя пакета в конфиге — `base-jail`, а префикс
`FreeBSD-set-` Bastille подставляет сама: реально ставится `FreeBSD-set-base-jail`.

### Дерево датасетов

```
$ sudo zfs list -r zroot/tank/jails
NAME                                     USED  AVAIL  REFER  MOUNTPOINT
zroot/tank/jails                         515M  34.9G   104K  /usr/local/bastille
zroot/tank/jails/backups                  96K  34.9G    96K  /usr/local/bastille/backups
zroot/tank/jails/cache                   192K  34.9G    96K  /usr/local/bastille/cache
zroot/tank/jails/cache/15.1-RELEASE       96K  34.9G    96K  /usr/local/bastille/cache/15.1-RELEASE
zroot/tank/jails/jails                    96K  34.9G    96K  /usr/local/bastille/jails
zroot/tank/jails/logs                     96K  34.9G    96K  /var/log/bastille
zroot/tank/jails/releases                514M  34.9G    96K  /usr/local/bastille/releases
zroot/tank/jails/releases/15.1-RELEASE   514M  34.9G   514M  /usr/local/bastille/releases/15.1-RELEASE
zroot/tank/jails/templates                96K  34.9G    96K  /usr/local/bastille/templates
```

Релиз — 514 МБ, это и есть установленный `FreeBSD-set-base-jail`.

```
$ sudo bastille list
 JID  Name        Boot  Prio  State  Type   IP Address  Published Ports  Release  Tags
```

Пусто — **так и должно быть**: `bastille list` показывает jail'ы, а их создание
(`bastille create`) запланировано на День 3. Релиз проверяется отдельно:

```sh
sudo bastille list releases
```

```
15.1-RELEASE-p6
```

> **Уточнение (2026-11-06):** `15.1-RELEASE-p6` — это **не другое имя релиза**, а
> patch-level userland'а внутри `15.1-RELEASE`. В Bastille 1.4.4 диспетчер
> вызывает `list_release "-p"` безусловно (`list.sh`), и флаг `-p` печатает
> `USERLAND_VERSION` из `bin/freebsd-version`. Имя каталога релиза — то, что
> показывает `zfs list` для `zroot/tank/jails/releases`, то есть
> `15.1-RELEASE`. Именно его и надо указывать в `bastille create`: проверка идёт
> по существованию каталога (`create.sh`: `[ ! -d "${bastille_releasesdir}/${RELEASE}" ]`).


## Грабли

#### Подводные камни Дня 2

**`bastille setup firewall` переписывает наш `pf.conf` — и это ломает доступ к
ноде.** Проверено по исходникам 1.4.4 (`setup.sh`, функция `configure_pf`): если
`/etc/pf.conf` существует и не создан Bastille, Bastille **вставляет свой блок
в начало файла**:

```
## Bastille firewall configuration - start
ext_if="vtnet0"

set block-policy return
scrub in on $ext_if all fragment reassemble
set skip on lo

table <jails> persist
nat on $ext_if from <jails> to any -> ($ext_if:0)
rdr-anchor "rdr/*"

block in all
pass out quick keep state
antispoof for $ext_if

anchor "bastille/*"
pass in proto tcp from any to any port ssh flags S/SA keep state
## Bastille firewall configuration - end
```

В PF выигрывает **последнее совпавшее** правило («For `block` and `pass`, the last
matching rule decides what action is taken», `pf.conf(5)`, раздел PACKET FILTERING;
OpenBSD PF FAQ: «The last matching rule wins»), поэтому блок Bastille сам по себе
не «обрубает» SSH — наши разрешения, стоящие ниже, его перебьют. Реальный вред
в другом: дублируются `scrub`, NAT и anchor'ы, `set block-policy return` меняет
политику блокировки для всего ruleset, а `pass out quick keep state` из блока
Bastille оказывается выше нашего ruleset'а и становится терминальным для
исходящего трафика. Плюс файл в репозитории перестаёт соответствовать ноде.
Голый `bastille setup` (без опций) вызывает `configure_pf` наравне с остальными
шагами, поэтому он опасен так же.

Поэтому запускались только `setup storage` и `setup loopback`, а anchor'ы Bastille
добавляются в наш `pf-ruleset.conf` вручную — на Дне 3. Блок Bastille заодно
показывает, что он ожидает увидеть: `table <jails>`, `nat from <jails>`,
`rdr-anchor "rdr/*"`, `anchor "bastille/*"` и `set skip on lo` — то есть ровно то,
что мы и собирались дописать.

**`setup storage` не создаёт датасеты.** Он только пишет два параметра в конфиг.
Дерево создаёт `bootstrap`. Кто-то, ожидая датасет сразу после `setup storage`,
не дождётся его — и решит, что ZFS-режим не включился.

**`setup loopback` изменил `/etc/rc.conf` на ноде** — добавил
`cloned_interfaces+=lo1` и `ifconfig_lo1_name="bastille0"`. Значит, копия
`config/fbsd-3-sel/etc/rc.conf` в репозитории устарела: инвариант папки `config/`
— «как применено», и её надо обновить под фактическое состояние.

**Клонированный `bastille0` принадлежит группе `lo`, а не `lo0`.** Значит,
`set skip on lo0` из текущего ruleset не покрывает трафик jail'ов, и в День 3
нужно менять на `set skip on lo`. В собственном блоке Bastille `set skip on lo`
уже есть — то есть наша правка совпадает с тем, что Bastille считает правильным.


## Артефакты

- `bastille.conf` — в [`config/fbsd-3-sel/`](../../config/fbsd-3-sel/)
- Дерево датасетов `zroot/tank/jails`

## Открытые пункты

**День 2 — выполнен 2026-11-05**

- [x] `pkg install bastille` — установлена Bastille 1.4.4
- [x] `bastille.conf`: `bastille_zfs_enable=YES`, `bastille_zfs_zpool=zroot`, `bastille_zfs_prefix=tank/jails`
- [x] `bastille setup storage` — безопасно, только пишет параметры в конфиг
- [x] `bastille setup loopback` — клонирован `lo1`, переименован в `bastille0`
- [x] `bastille bootstrap --pkgbase 15.1-RELEASE` — создан релиз `FreeBSD-set-base-jail`
- [x] Дерево датасетов создано bootstrap'ом: `zroot/tank/jails` → `/usr/local/bastille`
- [ ] `bastille0` поднят и `cloned_interfaces` в `rc.conf` зафиксирован
- [ ] `config/fbsd-3-sel/etc/rc.conf` обновлён под изменения Bastille
