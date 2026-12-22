Xray/XKeen Dashboard + tunnel updater v6
========================================

Это единый пакет: предыдущий dashboard мониторинга и новая функция обновления
туннелей устанавливаются вместе.

В одном интерфейсе есть:
- UP / DOWN по Xray Observatory;
- Ping;
- Cost из leastLoad;
- Active IP за последние 60 секунд;
- Flows/60s;
- realtime-окно flows по клику на туннель;
- кнопка «Обновить туннели»;
- вставка vless:// ссылок в браузере;
- генерация 04_outbounds.json, 05_routing.json, 07_observatory.json;
- xray test ДО изменения рабочих файлов;
- подтверждение применения;
- backup + rollback;
- xkeen -restart;
- admin token для операций изменения конфигурации.

Установка / обновление
======================

1. Распаковать архив на Entware, например:

   mkdir -p /opt/tmp/xray-dashboard-v6
   tar -xzf /opt/xray-dashboard-admin-v6.tar.gz -C /opt/tmp/xray-dashboard-v6
   cd /opt/tmp/xray-dashboard-v6/xray-dashboard-admin-v6

2. Запустить БЕЗ аргументов:

   ./install.sh

3. Installer сам спросит:

   - LAN IP роутера;
   - порт dashboard (по умолчанию 1001);
   - локальный порт Xray Metrics (по умолчанию 11111);
   - путь к 05_routing.json;
   - путь к access.log;
   - подтверждение остановки старого lighttpd, если выбранный порт уже занят;
   - нужно ли менять найденный Xray Metrics listen;
   - нужно ли перезапустить Xray/XKeen после изменения Metrics.

4. В конце installer ВСЕГДА показывает:

   Dashboard URL
   Metrics URL
   Admin token
   путь к token-файлу
   путь к backup установщика

Admin token также хранится здесь:

   /opt/etc/xray-status/admin.token

Настройки установки:

   /opt/etc/xray-status/config.env

Пример:

   ROUTER_IP='10.11.11.11'
   DASHBOARD_PORT='1001'
   METRICS_PORT='11111'
   ROUTING='/opt/etc/xray/configs/05_routing.json'
   ACCESS_LOG='/opt/var/log/xray/access.log'

Архитектура
===========

Браузер
  -> http://LAN_IP:DASHBOARD_PORT/
  -> lighttpd
  -> index.html

metrics.cgi
  -> http://127.0.0.1:METRICS_PORT/debug/vars
  -> Xray Observatory + Ping
  -> Cost читается из 05_routing.json

flows.cgi
  -> Xray access.log
  -> Source IP / destination / outbound

Обновление туннелей
===================

1. Нажать «Обновить туннели».
2. Ввести admin token.
3. Вставить VLESS-ссылки.
4. Выбрать strategy (обычно leastLoad).
5. Нажать «Сгенерировать и проверить».

Рабочие файлы на этом этапе НЕ меняются.

Backend создаёт staging-каталог, генерирует:

   04_outbounds.json
   05_routing.json
   07_observatory.json
   generation_summary.json

Затем создаёт временную полную копию /opt/etc/xray/configs, подменяет в ней
только 04/05/07 и выполняет:

   /opt/sbin/xray run -test -confdir <temporary_confdir>

Если тест успешен, появляется кнопка:

   «Применить и перезапустить Xray»

После подтверждения:

- создаётся backup текущих 04/05/07;
- новые файлы атомарно устанавливаются;
- выполняется повторный `xray run -test` уже рабочего confdir;
- выполняется /opt/sbin/xkeen -restart.

При ошибке конфигурации или рестарта выполняется rollback.

Основные файлы
==============

/opt/www/xray-status/index.html
/opt/www/xray-status/cgi-bin/metrics.cgi
/opt/www/xray-status/cgi-bin/flows.cgi
/opt/www/xray-status/cgi-bin/generate.cgi
/opt/www/xray-status/cgi-bin/apply.cgi

/opt/lib/xray-status/xkeen_generator.py
/opt/lib/xray-status/admin_backend.py

/opt/etc/lighttpd-xray.conf
/opt/etc/init.d/S80xray-status
/opt/etc/xray-status/config.env
/opt/etc/xray-status/admin.token

/opt/var/lib/xray-status/staging/
/opt/var/lib/xray-status/backups/

Диагностика
===========

Dashboard:

   /opt/etc/init.d/S80xray-status status
   netstat -lntp | grep ':1001'
   cat /opt/var/log/lighttpd-xray.log

Admin token:

   cat /opt/etc/xray-status/admin.token

Текущие параметры:

   cat /opt/etc/xray-status/config.env

Metrics:

   . /opt/etc/xray-status/config.env
   wget -qO- http://127.0.0.1:$METRICS_PORT/debug/vars | jq '.observatory | keys | length'

Dashboard metrics API:

   . /opt/etc/xray-status/config.env
   wget -qO- http://$ROUTER_IP:$DASHBOARD_PORT/cgi-bin/metrics.cgi | jq .

Flows API:

   . /opt/etc/xray-status/config.env
   wget -qO- http://$ROUTER_IP:$DASHBOARD_PORT/cgi-bin/flows.cgi | jq '.[-5:]'

Безопасность
============

Metrics слушает только 127.0.0.1 и не должен публиковаться в LAN.
Dashboard работает по HTTP. Admin token защищает POST-операции изменения,
но HTTP не шифрует token в сети. Поэтому доступ к DASHBOARD_PORT желательно
разрешать только из management LAN / своих устройств правилами Keenetic.

Генератор
=========

Linux/Python-генератор повторяет логику PowerShell v3:
- leastLoad + observatory по умолчанию;
- expected=6;
- maxRTT=5s;
- baselines=["1s"];
- slow nodes cost=4.0;
- Germany.0005 cost=0.8;
- anti-whitelist cost=1.0;
- probeUrl=https://www.google.com/generate_204;
- probeInterval=90s;
- routing rules перенесены из v3.

v3 UI update:
- Added '?' help next to Strategy in the tunnel update dialog.
- Help explains leastLoad, random, roundRobin and how Observatory/Cost behave in this generator.


v5 restart logic:
- xkeen -restart is launched detached from CGI;
- success is determined by Xray PID change + Metrics recovery, not shell completion time;
- rollback occurs only if Xray restart is not actually confirmed.

v6 safety fixes:
- Исправлено дублирование короткого suffix в тегах: e8b8-e8b8 -> e8b8.
- Используется актуальная команда проверки: /opt/sbin/xray run -test -confdir ...
- Любые дополнительные JSON с top-level observatory автоматически исключаются из staging.
- При Apply конфликтующие Observatory сохраняются в backup, удаляются из рабочего confdir и после успешного запуска архивируются в /opt/etc/xray/disabled/.
- При rollback конфликтующие Observatory возвращаются на прежнее место.
- После restart для leastLoad проверяется не только PID и Metrics, но и реальное наполнение Observatory: не менее 80% ожидаемых тегов должны появиться и минимум один outbound должен быть alive.
- Runtime health-check ждёт до 200 секунд; только после него Apply считается успешным.


=== v7.0 — compatibility with current Xray ===
- VLESS outbound generation migrated from removed settings.vnext[].users[] to flat settings:
  address, port, id, encryption, level, optional flow.
- Removed invalid/obsolete VLESS user field security=auto.
- WebSocket share links now preserve path and host in wsSettings.
- HTTPUpgrade share links preserve path and host.
- XHTTP uses mode/path/optional host and preserves URL-encoded JSON `extra` when present.
- Existing leastLoad/Observatory, backup, rollback and health-check logic is unchanged.
