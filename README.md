# Xray Observatory Dashboard for Keenetic

[![Build Observatory](https://github.com/kmvkos/xray-observatory/actions/workflows/build.yml/badge.svg)](https://github.com/kmvkos/xray-observatory/actions/workflows/build.yml)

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

Установщик использует существующие параметры из `/opt/etc/xray-status/config.env` и сохраняет непустой `admin.token`. Перед обновлением рекомендуется резервное копирование конфигурации Xray.

## Проверка

Версия:

```sh
cat /opt/lib/xray-status/VERSION
```

Metrics:

```sh
netstat -lntp | grep 11111
curl -fsS http://127.0.0.1:11111/debug/vars | jq '.observatory | length'
```

Живые узлы:

```sh
curl -fsS http://127.0.0.1:11111/debug/vars \
  | jq '[.observatory[] | select(.alive == true)] | length'
```

В рабочем `confdir` должен быть только один top-level `observatory`:

```sh
for f in /opt/etc/xray/configs/*.json; do
  jq -e '.observatory' "$f" >/dev/null 2>&1 && echo "$f"
done
```

## Совместимость Xray

В Xray 26.12.22 старый формат VLESS `settings.vnext` удалён. Существующие конфигурации необходимо проверить и при необходимости мигрировать в flat `settings`. Установка панели сама по себе не гарантирует миграцию старых outbounds. Перед перезапуском проверьте:

```sh
XRAY_LOCATION_ASSET=/opt/etc/xray/dat /opt/sbin/xray run -test -confdir /opt/etc/xray/configs
```

При ошибке не перезапускайте Xray до исправления конфигурации.

Стабильная версия (main): **8.2**

## Сборка из исходников

Исходники находятся в `src/`. GitHub Actions проверяет синтаксис установщика и Python, собирает архив, проверяет gzip/tar и публикует пакет вместе с SHA256SUMS и VERSION. Эти проверки не заменяют тестирование на Keenetic.

## Безопасность

Не публикуйте административный токен, VLESS UUID и рабочие конфигурации. Не открывайте порт панели в интернет.

## Control Center 9.0 RC1 (ветка develop-v9)

Экспериментальная версия. Стабильная v8.2 остаётся в main.
После успешной сборки в Actions установить тестовую версию поверх 8.2:

```sh
cd /opt/tmp
curl -fL https://raw.githubusercontent.com/kmvkos/xray-observatory/develop-v9/install-from-github.sh -o install-v9.sh
OBS_REF=develop-v9 sh ./install-v9.sh
```

Перейдите по ссылке Control Center на привычной странице панели или откройте
`/control.html`. Текущий admin.token используется без нового логина.
Существующий экран мониторинга и генератор оставлены.
Канал обновлений сохраняется в /opt/etc/xray-status/update.ref.

- История Observatory: фоновый сбор раз в минуту, до 7 дней / 32 MiB,
  статистика uptime по полученным наблюдениям; график выбранного узла.
- Клиенты: IP и записи access.log за 60 секунд, не точное число сессий.
- Ресурсы: CPU, RAM, uptime, свободное место /opt, температуры sysfs, RX/TX интерфейсов.
- Управление балансировкой: точные VLESS selector, Cost для leastLoad, без удаления outbounds.
- Проверка скорости: отдельный временный Xray и 1 MiB через Cloudflare, запускается вручную.
- GeoIP: при наличии локального geoiplookup с базой; внешняя геолокация не используется.
- Подписки: сохранение списка, HTTPS без редиректов, периодическое скачивание предпросмотра;
  применение остаётся через генератор с подтверждением. Никаких автоматических рестартов подписок.
- Редактор routing, журналы, резервные копии JSON, экспорт и импорт, обновление из браузера.
- Счётчики Xray Stats API доступны, если API уже настроен на 127.0.0.1 и в
  config.env задан STATS_API='127.0.0.1:10085' (укажите фактический порт).
  Панель не включает API автоматически и не выдумывает трафик отдельных IP.
- Уведомления и отдельная авторизация отсутствуют.

Перед установкой сохраните текущую панель и конфигурацию Xray.
Пакет проходит синтаксические и модульные тесты, но RC требует теста на реальном Keenetic.
