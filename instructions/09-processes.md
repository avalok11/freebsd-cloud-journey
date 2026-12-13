# Шпаргалка: процессы и ресурсы

Что нагружает ноду и сколько памяти ушло.

## Процессы

| Команда | Что делает |
|---|---|
| `top` | список процессов, обновляется |
| `top -a` | показать аргументы команд |
| `top -SHJ` | с системными процессами и jail'ами |
| `top -o cpu` | сортировка по CPU |
| `top -o size` | сортировка по памяти |
| `top -p <pid>` | один процесс |
| `ps aux` | все процессы с владельцем и RSS |
| `ps -ax \| grep nginx` | поиск процесса |
| `ps -o pid,ppid,rss,command -p <pid>` | поля конкретного процесса |
| `pgrep -l nginx` | PID по имени |
| `pkill nginx` | отправить сигнал по имени |
| `kill -TERM <pid>` | корректное завершение |
| `kill -9 <pid>` | принудительное завершение |
| `renice +10 <pid>` | понизить приоритет |

## Ресурсы процесса

| Команда | Что делает |
|---|---|
| `procstat -r <pid>` | лимиты процесса (rlimit) |
| `procstat -v <pid>` | карта памяти процесса |
| `procstat -f <pid>` | открытые файлы |
| `procstat -t <pid>` | потоки |
| `procstat -k <pid>` | стек ядра |
| `procstat -a <pid>` | всё вместе |

## Система

| Команда | Что делает |
|---|---|
| `systat -vmstat` | CPU, память, своп |
| `systat -iostat` | дисковая активность |
| `systat -netstat` | сеть |
| `vmstat 1` | сводка каждую секунду |
| `iostat 1` | ввод-вывод |
| `gstat` | нагрузка на диски |
| `swapinfo` | использование свопа |
| `df -h` | занятость файловых систем |
| `du -sh <путь>` | размер каталога |
| `zpool iostat 1` | нагрузка на ZFS-пул |
| `sysctl hw.physmem` | объём памяти |
| `sysctl vfs.zfs.arc_max` | потолок ARC |

## Лимиты jail'ов (rctl)

| Команда | Что делает |
|---|---|
| `rctl -a` | все действующие лимиты |
| `rctl jail:web:memoryuse:deny=4G/jail` | задать лимит вручную |
| `bastille limits <jail> list` | лимиты jail'а |
| `bastille limits <jail> add memoryuse 4G` | потолок памяти |
| `bastille limits <jail> add maxproc 256` | число процессов |

Имя rctl-правила на число процессов — `maxproc`, а не `nproc`.

## Наш стенд

- Нода: 4 vCPU, 8 ГБ RAM; `swapinfo` показывает `Used 0`.
- JVM Metabase: `-Xmx3g`, RSS около 1,2 ГБ; лимит jail'а `memoryuse 4G`, `maxproc 256`.
- PostgreSQL: 300–400 МБ RSS; ARC ограничен 2 ГБ.
- `swapinfo` во FreeBSD **не поддерживает `-s`** — только `swapinfo`, `-h`, `-g`, `-k`, `-m`.
- Применение лимитов через `bastille template` перезапускает jail: соединения рвутся на пару секунд.
