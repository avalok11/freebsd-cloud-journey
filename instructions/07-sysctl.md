# Шпаргалка: sysctl

Чтение, запись, постоянные значения и сводка по нашему стенду.

## Команды

| Команда | Что делает |
|---|---|
| `sysctl <имя>` | значение параметра |
| `sysctl -a` | все параметры |
| `sysctl -a \| grep -i zfs` | поиск по имени |
| `sysctl -N kern.features` | только имена параметров |
| `sysctl -d <имя>` | описание параметра |
| `sysctl <имя>=<значение>` | запись до перезагрузки |
| `sysctl -f /etc/sysctl.conf` | применить файл постоянных значений |
| `sysctl hw.ncpu` | число процессоров |
| `sysctl hw.physmem` | объём памяти |
| `sysctl kern.osrelease` | версия ядра |
| `sysctl kern.features.vimage` | поддержка VNET (нужна jail'ам) |
| `sysctl kern.features.jail` | поддержка jail |
| `sysctl security.jail.*` | параметры jail-подсистемы |
| `jexec <jail> sysctl -a` | что видно внутри jail'а |

## Постоянные значения

| Где | Что задаёт |
|---|---|
| `/etc/sysctl.conf` | параметры ядра, применяются при загрузке |
| `/boot/loader.conf` | параметры загрузчика (не sysctl, но рядом) |
| `/etc/rc.conf` | переменные rc-подсистемы: `gateway_enable`, `pf_enable`, `sshd_enable` |
| `sysrc <имя>=<значение>` | запись в `/etc/rc.conf` |

Важно: `sysrc` пишет в `/etc/rc.conf`, а Bastille читает только свой
`/usr/local/etc/bastille/bastille.conf` — это разные файлы.

## Наш стенд: что применено и что проверить

| Параметр | Значение | Где задано |
|---|---|---|
| `net.inet.ip.forwarding` | `1` | `gateway_enable="YES"` в `rc.conf` — хост маршрутизирует трафик jail'ов |
| `vfs.zfs.arc_max` | 2 ГБ | **в плане**, проверить `/etc/sysctl.conf` на ноде |
| `net.link.bridge.pfil_*` | не трогали | мост без физического интерфейса, трафик jail'ов идёт через маршрутизацию |
| `security.bsd.see_jail_proc` | пример из теории | хост видит процессы jail'ов |
| `security.bsd.see_jail_sysctl` | пример из теории | хост видит sysctl jail'ов |
| `kern.features.vimage` | `1` | поддержка VNET в ядре |

Проверка на ноде одной командой:

```sh
sysctl net.inet.ip.forwarding vfs.zfs.arc_max kern.features.vimage
```

## Не sysctl, но рядом

| Параметр | Где |
|---|---|
| `bastille_zfs_enable`, `bastille_zfs_zpool`, `bastille_zfs_prefix` | `/usr/local/etc/bastille/bastille.conf` |
| `bastille_network_gateway` | там же; `sysrc` его не меняет |
| `cloned_interfaces`, `ifconfig_bridge0` | `/etc/rc.conf` |
| `sshd_enable`, `ntpd_enable`, `pf_enable`, `sshguard_enable` | `/etc/rc.conf` |
| `LIMITS add memoryuse 4G` | шаблон Bastillefile, rctl-лимит jail'а |

## Наш стенд: контекст

- Нода `fbsd-3-sel`: 4 vCPU, 8 ГБ RAM; jail'ы `web`, `pg`, `metabase`.
- Память впритык: PostgreSQL ~300–400 МБ, JVM Metabase до 3,5 ГБ, ARC до 2 ГБ, bhyve 1 ГБ.
- swap на ноде не используется (проверено `swapinfo`).
- Полный список применённых значений — в `config/fbsd-3-sel/etc/rc.conf` и `/etc/sysctl.conf` на ноде.
