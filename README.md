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

## Требования

- Keenetic с Entware;
- XKeen/Xray;
- доступ к Entware от `root`;
- интернет-доступ с роутера к GitHub.

Installer сам ставит необходимые Entware-пакеты:
`python3`, `jq`, `lighttpd`, `lighttpd-mod-cgi`, `coreutils-dirname`.

## Установка

```sh
cd /opt/tmp
wget -O xray-observatory.tar.gz \
  https://github.com/kmvkos/xray-observatory/archive/refs/heads/main.tar.gz

rm -rf /opt/tmp/xray-observatory-main
tar -xzf xray-observatory.tar.gz -C /opt/tmp
cd /opt/tmp/xray-observatory-main
./install.sh
```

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

После первой установки:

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

Updater сохраняет существующие настройки и admin token и запускает installer в non-interactive режиме с текущими значениями.

## Проверка Observatory

```sh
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

## Версия

Текущая версия: **8.1**
