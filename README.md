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

Текущая версия (main): **9.0.3**

## Сборка из исходников

Исходники находятся в `src/`. GitHub Actions проверяет синтаксис установщика и Python, собирает архив, проверяет gzip/tar и публикует пакет вместе с SHA256SUMS и VERSION. Эти проверки не заменяют тестирование на Keenetic.

## Безопасность

Не публикуйте административный токен, VLESS UUID и рабочие конфигурации. Не открывайте порт панели в интернет.

## Control Center 9.0.3

Основная ветка main. Для перехода с v8.2 или RC:

```sh
cd /opt/tmp
curl -fL https://raw.githubusercontent.com/kmvkos/xray-observatory/main/install-from-github.sh -o install-v9.sh
OBS_REF=main sh ./install-v9.sh --yes
```

Control Center открывается по привычному адресу `/` (также `/control.html`). Старый экран и генератор — `/legacy.html`. Текущий admin.token используется без нового логина.
Существующий экран мониторинга и генератор оставлены.
По умолчанию updater использует main.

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
Пакет проходит синтаксические и модульные тесты, но требуется проверка на реальном Keenetic. Установщик проверяет HTTP-ответы до записи VERSION; при ошибке откатывается.

### Исправления 9.0.2
- Чтение конфигураций Xray с комментариями и завершающими запятыми. Ошибки отдельных файлов не скрывают остальные туннели.
- В обзоре и туннелях: Ping, Cost (сортировка), Active IP, Flows/60s и детализация.
- Клиенты из access.log: 60 секунд, 15 минут, 1 час; диагностика доступности журнала. По умолчанию время журнала UTC, как в v8; для локального времени добавьте `ACCESS_LOG_TZ=LOCAL` в config.env.
- Генератор VLESS в отдельном разделе и из обзора/туннелей, проверка и подтверждение перед применением. Токен прежний.

### Интерфейс 9.0.3
- Единая таблица туннелей с поиском, фильтрацией состояния, сортировкой Ping, Cost и числа клиентов. Настройки отдельного туннеля открываются в диалоге.
- Диагностика IP и страны сервера использует DNS и локальную базу GeoIP, если она установлена. Это не проверка внешнего IP выхода. Без базы показывается IP и объяснение ограничения.
- В диалоге доступны управление балансировкой, пробная скорость и обращения клиентов за последние 60 секунд.
- Автообновление раз в 10 секунд, без сброса введённого фильтра; его можно отключить. В центре обновлений — автоматический опрос статуса установки.
- В CI добавлена проверка сценариев интерфейса с имитированными ответами CGI.
