# Шпаргалка: SSH

Подключение, ключи, сертификаты, туннели, ограничения.

## Подключение

| Команда | Что делает |
|---|---|
| `ssh user@host` | обычное подключение |
| `ssh -p 2222 user@host` | нестандартный порт |
| `ssh -i ~/.ssh/key user@host` | конкретный ключ |
| `ssh -J jump user@target` | через jump-host |
| `ssh -v user@host` / `-vvv` | отладочный вывод |
| `ssh -o BatchMode=yes user@host` | без вопросов, для скриптов |
| `ssh -o ConnectTimeout=5 user@host` | таймаут подключения |
| `ssh -o StrictHostKeyChecking=no user@host` | не спрашивать про host-ключ (не для прода) |
| `ssh user@host 'команда'` | выполнить команду и выйти |

## Туннели

| Команда | Что делает |
|---|---|
| `ssh -N -L 5432:10.10.10.20:5432 fbsd-3-sel` | локальный порт → сервис за нодой |
| `ssh -L 3000:10.10.10.21:3000 fbsd-3-sel` | то же для Metabase |
| `ssh -N -f -L 5432:10.10.10.20:5432 fbsd-3-sel` | в фоне |
| `ssh -D 1080 fbsd-3-sel` | SOCKS-прокси |
| `ssh -R 8080:localhost:80 fbsd-3-sel` | обратный туннель |

## Ключи и сертификаты

| Команда | Что делает |
|---|---|
| `ssh-keygen -t ed25519 -f ~/.ssh/key` | сгенерировать ключ |
| `ssh-keygen -t ed25519 -f ~/.ssh/key -N ""` | ключ без passphrase — для сервисных |
| `ssh-keygen -l -f ~/.ssh/key.pub` | отпечаток ключа |
| `ssh-keygen -R host` | убрать host-ключ из `known_hosts` |
| `ssh-keygen -s ca_key -I id -n principal -V +52w key.pub` | подписать ключ сертификатом CA |
| `ssh-keygen -L -f key-cert.pub` | посмотреть содержимое сертификата |
| `ssh-copy-id -i ~/.ssh/key.pub user@host` | положить публичный ключ в `authorized_keys` |
| `ssh-agent -s` / `ssh-add ~/.ssh/key` | агент и добавление ключа |
| `ssh-add -l` | ключи в агенте |

Сертификат должен лежать **рядом с приватным ключом**: `<имя_ключа>-cert.pub`.

## Копирование

| Команда | Что делает |
|---|---|
| `scp file user@host:/path` | один файл |
| `scp -r dir user@host:/path` | каталог |
| `scp -J jump file user@target:/path` | через jump-host |
| `rsync -avz -e ssh src/ user@host:/dst/` | синхронизация с докачкой |

## Конфигурация

| Где | Что задаёт |
|---|---|
| `~/.ssh/config` | `Host`, `HostName`, `User`, `Port`, `IdentityFile`, `ProxyJump`, `LocalForward`, `ServerAliveInterval` |
| `/etc/ssh/sshd_config` | `PasswordAuthentication no`, `PermitRootLogin no`, `TrustedUserCAKeys`, `RevokedKeys`, `HostCertificate`, `AuthorizedPrincipalsFile`, `AllowTcpForwarding`, `PermitOpen` |
| `/etc/ssh/auth_principals/<user>` | ограничения по principal: `from=`, `command=`, `no-pty`, `no-port-forwarding` |
| `sshd -t` | проверить конфиг без перезапуска |
| `sshd -T \| grep -i permitopen` | что реально разрешено |
| `service sshd reload` | перечитать конфиг |

## Наш стенд

- SSH-CA на `fbsd-ca-sel`: `/usr/local/sshca/`, User CA + Host CA, CRL в `/etc/ssh/ca/revoked_keys`.
- Пользовательские сертификаты — TTL 8 ч, host-сертификаты — 52 недели.
- На `fbsd-2-sel` вход только через `ssh -J fbsd-3-sel`; TOTP там снят.
- Сервисная учётка `zfs-repl`: `from="172.16.0.5"`, `force-command` на `zfs receive`, `no-pty`.
- Для туннеля к БД в `sshd_config` добавлено `PermitOpen 10.10.10.20:5432`.
- Приватные ключи на Mac и на нодах; в репозиторий не попадают.
