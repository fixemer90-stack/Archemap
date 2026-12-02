# E24.S03: Главная, кабинет и сервисные экраны

Статус: ✅ Принято в объёме поставки · [Фича](FEATURE.md)

## Что сделать

Проверить и выровнять главную, вход/регистрацию, кабинет, настройки, страницы продуктов, биллинг и бизнес-дашборд. Сохранить основной призыв, Telegram оставить в футере. Фильтры и даты складываются по сетке, таблицы адаптируются локально.

Затронутые области: `frontend/src/app/`, `frontend/src/components/product-surface/`, `frontend/src/components/admin/`.

## Приёмка

- **Расширенная приёмка, не входит в условия закрытия:** На 320 и 390 px доступны CTA, навигация, формы и фильтры; ошибочные, пустые и загружаемые состояния не ломают сетку; роли и покупка не изменены.

## Browser-проверка уточнения данных рождения

Обычный `npm run test:e2e` в CI запускает Next.js в dev-режиме с `NEXT_PUBLIC_BIRTH_DATA_REFINEMENT_ENABLED=true`. Подмена API разрешает уточнение для тестового профиля, но не включает сам интерфейс: Next.js встраивает `NEXT_PUBLIC_*` при сборке, поэтому изменение переменной при старте готовой сборки не действует.

Для локальной standalone-проверки соберите два отдельных checkout одной ревизии без локальных `.env` и выполните команды из `frontend/` в каждом из них. Используйте свободный loopback-порт, не переиспользуйте чужой сервер. Для сборки с настройками измерительного прогона оставьте флаг выключенным (`false`); для отдельной проверки формы установите `true` **только** при локальной сборке.

```sh
# Укажите true для отдельного прогона формы или false для флагов perf-сборки.
BIRTH_DATA_BUILD_FLAG=false
BACKEND_URL=http://127.0.0.1:1 NEXT_TELEMETRY_DISABLED=1 \
  NEXT_PUBLIC_BIRTH_DATA_REFINEMENT_ENABLED="$BIRTH_DATA_BUILD_FLAG" npm run build
mkdir -p .next/standalone/.next/static
cp -a .next/static/. .next/standalone/.next/static/
cp -a public .next/standalone/
(cd .next/standalone && HOSTNAME=127.0.0.1 PORT=31429 node server.js)
```

После запуска сервера выполните в другом терминале из того же `frontend/`:

```sh
# off для false / perf-сборки; on для true.
PLAYWRIGHT_E24_BIRTH_DATA_REFINEMENT=off PLAYWRIGHT_BASE_URL=http://127.0.0.1:31429 \
  npm run test:e2e -- --config=playwright.local-build.config.ts \
  e24-protected-product-mobile.spec.ts --grep 'birth-data review' \
  --project=chromium-desktop --project=chromium-mobile
```

`PLAYWRIGHT_E24_BIRTH_DATA_REFINEMENT` задаёт только ожидание теста: `on` (по умолчанию) проверяет сравнение старых и новых данных, `off` проверяет, что после загрузки профиля раздел и кнопка уточнения отсутствуют. Оба режима выполняют по четыре проверки (320 и 390 px на обоих проектах Chromium), без пропусков. Флаг не меняет отдельный сценарий `settings-birth-data.spec.ts`: его функциональные проверки требуют сборку с включённым уточнением.
