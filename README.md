# Xray Observatory Dashboard for Keenetic

Локальная веб-панель для **Keenetic + Entware + XKeen/Xray**.

## Возможности

- состояние VLESS-узлов через Xray Observatory;
- `UP / DOWN`, задержка и `Cost` для `leastLoad`;
- Active IP и Flows за последние 60 секунд;
- обновление списка VLESS-туннелей из браузера;
- staging + `xray run -test` перед применением;
- backup / rollback;
- защита от конфликтующих `observatory`-конфигов;
- блокировка параллельного `Apply`;
- проверка запуска Xray, Metrics и Observatory после применения;
- обновление самой панели прямо с GitHub.

## Установка на Keenetic

Самый простой вариант:

```sh
cd /opt/tmp
curl -fL --connect-timeout 15 \
  https://raw.githubusercontent.com/kmvkos/xray-observatory/main/install-from-github.sh \
  -o install-xray-observatory.sh
sh install-xray-observatory.sh
```

Bootstrap проверит SHA-256 пакета и затем запустит обычный интерактивный installer.

По умолчанию:

- Dashboard: `:1001`
- Metrics: `127.0.0.1:11111`
- Routing: `/opt/etc/xray/configs/05_routing.json`
- Access log: `/opt/var/log/xray/access.log`

Admin token:

```sh
cat /opt/etc/xray-status/admin.token
```

## Обновление с GitHub

Проверить наличие обновления:

```sh
xray-observatory-update --check
```

Обновить:

```sh
xray-observatory-update
```

Переустановить текущую версию:

```sh
xray-observatory-update --force
```

Updater:

1. скачивает `VERSION`;
2. скачивает пакет и `SHA256SUMS`;
3. проверяет SHA-256;
4. распаковывает пакет;
5. запускает installer с текущими настройками;
6. восстанавливает последнюю версию самого updater из GitHub.

Существующие `/opt/etc/xray-status/config.env` и `admin.token` сохраняются.

## Проверка

Версия:

```sh
cat /opt/lib/xray-status/VERSION
```

Metrics:

```sh
netstat -lntp | grep 11111
wget -qO- http://127.0.0.1:11111/debug/vars | jq '.observatory | length'
```

Живые узлы:

```sh
wget -qO- http://127.0.0.1:11111/debug/vars \
  | jq '[.observatory[] | select(.alive == true)] | length'
```

В рабочем `confdir` должен быть только один top-level `observatory`:

```sh
for f in /opt/etc/xray/configs/*.json; do
  jq -e '.observatory' "$f" >/dev/null 2>&1 && echo "$f"
done
```

## Совместимость Xray

Генератор использует современный flat VLESS outbound format (`settings.address`, `settings.port`, `settings.id`, ...), совместимый с Xray, где старый `settings.vnext` удалён.

Текущая версия: **8.1**
