# Шпаргалки

Одна страница A4 на тему: команда и её назначение в одну строку, внизу блок
«Наш стенд» с тем, что относится к нашему стенду на `fbsd-3-sel`.

Каждая тема — два файла: `NN-тема.md` (исходник) и `NN-тема.pdf` (готово к печати).

| Файл | Тема |
|---|---|
| [01-zfs-disks](./01-zfs-disks.md) | Диски, пулы, датасеты: `zpool`, `zfs`, `geom`, `dd` |
| [02-jail-native](./02-jail-native.md) | Jail через нативный `jail` |
| [03-bastille](./03-bastille.md) | Jail через Bastille |
| [04-network](./04-network.md) | Сеть: `ifconfig`, `netstat`, `sockstat`, `drill` |
| [05-pf](./05-pf.md) | PF: логика настройки и просмотр состояния |
| [06-ssh](./06-ssh.md) | SSH: ключи, сертификаты, туннели |
| [07-sysctl](./07-sysctl.md) | sysctl: сводка по применённым настройкам |
| [08-services](./08-services.md) | Сервисы и автозапуск: `service`, `sysrc`, логи |
| [09-processes](./09-processes.md) | Процессы и ресурсы: `top`, `ps`, `procstat`, `rctl` |
| [10-pkg](./10-pkg.md) | Пакеты: `pkg` |
| [11-psql](./11-psql.md) | PostgreSQL: `psql` |
| [12-zfs-snapshots-replication](./12-zfs-snapshots-replication.md) | ZFS: снапшоты и репликация |
| [13-tmux](./13-tmux.md) | tmux: работа в сессии на ноде |

Правила: только то, что реально нужно под рукой; никаких секретов, публичных IP
и паролей — как и в остальной документации репозитория.
