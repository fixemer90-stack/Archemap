# Переход YooKassa с тестового на боевой магазин

Статус: операторский runbook подготовлен; переключение и live-платёж не выполнялись.

Первичный аудит репозитория: 2026-09-12. Область и точки входа ниже сверены с текущим кодом при подготовке S16–S19.

Область переключения: первый платёж за период `astrotype_plus_monthly`. Текущая кнопка `/billing` создаёт checkout подписки. Legacy endpoint разовых платежей остаётся отдельной точкой входа; автосписания этим переключением не подтверждаются и не включаются.

## Задачи на доработку

| Задача                                                                                                             | Когда нужна                                                                                                         |
| ------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------- |
| [E6.S16 — фискализация](../features/E6-billing-subscriptions/S16-production-receipts.md)                           | До первого боевого платежа; нужен выбор схемы в магазине                                                            |
| [E6.S17 — остановка новых оплат](../features/E6-billing-subscriptions/S17-checkout-kill-switch.md)                 | До открытия checkout; можно делать независимо от кассы                                                              |
| [E6.S18 — готовность магазина и webhook](../features/E6-billing-subscriptions/S18-yookassa-merchant-readiness.md)  | До открытия checkout; безопасные проверки можно делать без боевых ключей, проверку самого магазина — только с ними  |
| [E6.S19 — возвраты и доступ](../features/E6-billing-subscriptions/S19-yookassa-refund-lifecycle.md)                | Ручная процедура до первого платежа; автоматизация до работы без ручного сопровождения и подписки на refund-события |
| [E6.S04 — боевое переключение и приёмка](../features/E6-billing-subscriptions/S04-production-webhook-readiness.md) | После закрытия перечисленных условий; реальная финансовая операция требует отдельного разрешения                    |

## 1. Что именно меняется

Astrotype уже обращается к единому API `https://api.yookassa.ru/v3`. Отдельного production URL в коде нет: тестовый или боевой магазин определяется парой `shopId` + `secret key`.

При переходе меняются:

- `YOOKASSA_SHOP_ID` — идентификатор боевого магазина;
- `YOOKASSA_SECRET_KEY` — секретный ключ боевого магазина;
- настройки уведомлений в личном кабинете боевого магазина;
- фискальный сценарий и разрешённые способы оплаты;
- операторский мониторинг и процедура возврата денег.

Не меняются:

- API URL YooKassa;
- публичный webhook Astrotype: `https://astrotype.ru/api/v1/payments/webhooks/yookassa`;
- return URL: `https://astrotype.ru/billing?checkout=return`;
- правило подтверждения: только server-to-server сверка YooKassa и локальная запись, а не возврат браузера.

## 2. Текущий контракт Astrotype

| Область                  | Реализовано сейчас                                                                                         |
| ------------------------ | ---------------------------------------------------------------------------------------------------------- |
| Создание checkout        | `/billing` вызывает `POST /api/v1/subscriptions/checkout`; legacy — `POST /api/v1/payments`                |
| План, используемый UI    | `astrotype_plus_monthly`; 999 RUB по текущему серверному каталогу, перепроверить на целевом SHA            |
| YooKassa confirmation    | redirect с возвратом на `/billing?checkout=return`                                                         |
| Capture                  | автоматический (`capture=true`)                                                                            |
| Webhook                  | `POST /api/v1/payments/webhooks/yookassa`                                                                  |
| Подтверждение            | backend получает canonical payment через YooKassa API                                                      |
| Успех                    | `status=succeeded` и `paid=true`                                                                           |
| Доступ                   | `payments.paid_at`, оплаченный период Plus и действующий entitlement; `account_tier` — статус              |
| Защита от повтора create | `Idempotence-Key` равен локальному `payments.id`                                                           |
| Пропущенный webhook      | Каноническая сверка в предусмотренном для неё пути; fallback не считается доказательством доставки webhook |

Исходники: `backend/app/modules/payments/`, `backend/app/modules/catalog/service.py`, `frontend/src/components/billing/billing-checkout-button.tsx`.

## 3. Стоп-факторы до переключения

Переключение в боевой режим запрещено, пока каждый пункт не имеет владельца и подтверждения.

### 3.1 Фискализация и чеки — обязательное решение

Текущий `POST /v3/payments` не передаёт объект `receipt`, данные покупателя, позиции чека, НДС или систему налогообложения.

До go-live ответственный за бухгалтерию/54-ФЗ должен подтвердить один из вариантов:

1. чеки полностью формируются настроенной внешней онлайн-кассой/решением YooKassa без `receipt` в запросе Astrotype; или
2. Astrotype должен передавать `receipt` — тогда сначала требуется отдельная code/story реализация и тестирование.

Без зафиксированного варианта нельзя считать платёжный контур production-ready.

### 3.2 Новые checkout закрыты по умолчанию

`CHECKOUT_ENABLED=false` (в том числе если настройка не задана) останавливает оба POST создания checkout до записи и вызова PSP. Вебхуки, сверка начатых платежей и действующий доступ остаются включёнными. [E6.S17](../features/E6-billing-subscriptions/S17-checkout-kill-switch.md) проверен локально; выкладка и приёмка на боевом контуре не выполнены. Резервный барьер Caddy описан в §10.

### 3.3 Возвраты не автоматизированы

Модель содержит статус `refunded`, но текущий webhook parser и service не обрабатывают объект `refund`. На первом запуске:

- не подписывать текущий endpoint на `refund.succeeded`;
- выполнять возвраты по согласованной ручной процедуре в YooKassa;
- отдельно сверять и документировать локальный доступ после возврата;
- автоматизацию возвратов реализовать отдельной Story до массового использования refund flow.

### 3.4 `YOOKASSA_WEBHOOK_SECRET` не является защитой текущего webhook

Настройка существует в `Settings`, но код её не использует. Текущий handler не проверяет HMAC: он получает payment id из уведомления, затем запрашивает canonical payment у YooKassa и сверяет id, сумму, валюту и metadata.

Не считать заполнение `YOOKASSA_WEBHOOK_SECRET` мерой готовности. Секрет не нужен текущему runtime и не должен подменять server-to-server reconciliation.

### 3.5 Production guard не проверяет YooKassa credentials

`backend/app/core/secrets.py` пока не включает `YOOKASSA_SHOP_ID` и `YOOKASSA_SECRET_KEY` в обязательные production secrets. Поэтому успешный старт backend не доказывает готовность платежей. Использовать отдельную credential-проверку из раздела 7.

## 4. Предварительные решения в личном кабинете YooKassa

До работ на VPS подтвердить:

- боевой магазин активирован и договор/анкета завершены;
- получены именно боевые `shopId` и secret key;
- разрешены нужные способы оплаты;
- выбран и проверен сценарий чеков/54-ФЗ;
- определены email/телефон покупателя, если они требуются выбранному сценарию чеков;
- согласованы назначение платежа, оферта, политика возвратов и контакт поддержки;
- назначены владелец переключения и оператор, который видит YooKassa, VPS, логи и PostgreSQL;
- выбран временной слот, в который можно выполнить реальный платёж на 999 RUB и при необходимости возврат.

Тестовые карты предназначены для тестового магазина. Финальный smoke с боевыми credentials — реальная финансовая операция.

## 5. Уведомления боевого магазина

Для текущей реализации зарегистрировать:

```text
https://astrotype.ru/api/v1/payments/webhooks/yookassa
```

События первого запуска:

- `payment.succeeded`;
- `payment.canceled`.

Не включать на этот endpoint события с другим object shape, в частности `refund.succeeded`, пока backend явно их не поддерживает.

Webhook должен быть доступен по публичному HTTPS без пользовательской авторизации. Caddy уже проксирует `/api/*` в backend.

Успешная доставка webhook сама по себе не доказывает оплату: Astrotype повторно получает payment через API YooKassa. Для валидной обработки endpoint возвращает HTTP 200.

## 6. Подготовка VPS

Рабочий каталог:

```bash
cd /opt/astrotype
```

### 6.1 Снимок и backup

Перед изменением credentials сделать snapshot VPS у провайдера и dump базы:

```bash
cd /opt/astrotype
mkdir -p backups
stamp=$(date -u +%Y%m%dT%H%M%SZ)
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T postgres \
  sh -lc 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' \
  > "backups/postgres-$stamp.sql"
test -s "backups/postgres-$stamp.sql"
```

Сохранить защищённую копию текущего env:

```bash
cp -p .env.production ".env.production.before-yookassa-$stamp"
chmod 600 ".env.production.before-yookassa-$stamp"
```

Не печатать secret key в терминальный лог, CI, issue или документацию.

### 6.2 Заполнить env

В `/opt/astrotype/.env.production`:

```dotenv
CHECKOUT_ENABLED=false
CHECKOUT_EDGE_BLOCK=false
YOOKASSA_SHOP_ID=<production-shop-id>
YOOKASSA_SECRET_KEY=<production-secret-key>
```

`FRONTEND_URL` должен оставаться:

```dotenv
FRONTEND_URL=https://astrotype.ru
```

Проверить только наличие, не значения:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production config >/dev/null
set -a
. ./.env.production
set +a
test -n "$YOOKASSA_SHOP_ID"
test -n "$YOOKASSA_SECRET_KEY"
```

После проверки очистить переменные текущей shell-сессии:

```bash
unset YOOKASSA_SHOP_ID YOOKASSA_SECRET_KEY
```

## 7. Deploy и credential probe

Пересобрать и перезапустить backend; worker получает тот же env, поэтому его также пересоздать:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build backend worker frontend caddy

docker compose -f docker-compose.prod.yml --env-file .env.production ps
curl -fsS https://astrotype.ru/api/v1/health
```

Проверить, что credentials принимаются API YooKassa, не выводя их:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T backend \
  python - <<'PY'
import os
import httpx

response = httpx.get(
    "https://api.yookassa.ru/v3/payments",
    params={"limit": 1},
    auth=(os.environ["YOOKASSA_SHOP_ID"], os.environ["YOOKASSA_SECRET_KEY"]),
    timeout=30,
)
print(f"YooKassa credential probe: HTTP {response.status_code}")
response.raise_for_status()
PY
```

Ожидается HTTP 200. HTTP 401 означает неверную пару магазина/ключа; не продолжать.

Проверить маршрут webhook извне безопасным невалидным JSON:

```bash
curl -i -X POST \
  -H 'Content-Type: application/json' \
  --data 'not-json' \
  https://astrotype.ru/api/v1/payments/webhooks/yookassa
```

Ожидается HTTP 400 `Invalid JSON`, а не 404/502/HTML frontend. Это доказывает маршрутизацию, но не доставку от YooKassa.

## 8. Последовательность cutover

1. Завершить checklist разделов 3–5.
2. Сделать snapshot, DB dump и защищённую копию env.
3. Установить боевые credentials и выполнить deploy.
4. Получить HTTP 200 от credential probe.
5. Зарегистрировать URL и два payment events в боевом кабинете YooKassa.
6. Выполнить внешний route probe и проверить backend/Caddy logs.
7. Проверить состояние OFF по §10.1. Только в отдельно разрешённое окно включить checkout по §10.1 и войти отдельным production-smoke пользователем. Открытие checkout и реальная оплата требуют разрешения; legacy SKU при этом не включать.
8. Открыть `https://astrotype.ru/billing` и создать checkout обычной кнопкой.
9. Проверить в YooKassa до оплаты: магазин боевой, сумма 999.00 RUB, описание ожидаемое.
10. Выполнить реальную оплату.
11. Провести readback из раздела 9.
12. Зафиксировать payment id, время, результат, ответственного и решение о возврате тестовой суммы. Не фиксировать PAN/CVC или secret key.

Не менять цену на лету ради smoke: production UI использует backend-owned catalog.

## 9. Обязательный readback после live-платежа

### 9.1 Логи

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production logs --since=15m backend \
  | grep -E 'payment_created|payment_status_updated|webhook_provider_reconciliation_failed|webhook_payment_mismatch|webhook_succeeded_without_paid_true'
```

Не публиковать raw webhook payload или платёжные реквизиты.

### 9.2 PostgreSQL

Открыть psql:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec postgres \
  sh -lc 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"'
```

Проверить пользователя, локальный payment и provider id:

```sql
select id, user_id, provider, provider_payment_id, amount, currency,
       status, paid_at, failed_at, cancelled_at, created_at
from payments
where user_id = '<production-smoke-user-id>'
order by created_at desc
limit 5;
```

Проверить реальную доставку webhook:

```sql
select id, provider, event_type, payment_id, processed,
       processed_at, error_message, created_at
from payment_webhooks
where payment_id = '<provider-payment-id>'
order by created_at desc;
```

Проверить доступ:

```sql
select id, user_id, product, status, source_payment_id,
       starts_at, expires_at, created_at
from entitlements
where user_id = '<production-smoke-user-id>'
order by created_at desc;

select id, account_tier
from users
where id = '<production-smoke-user-id>';

select id, user_id, status, current_period_start, current_period_end,
       metadata_json->>'plan_code' as plan_code
from subscriptions
where id = '<subscription-id-from-checkout>'
  and user_id = '<production-smoke-user-id>';
```

Критерий успешного cutover:

- YooKassa показывает payment `succeeded`, `paid=true`, 999.00 RUB;
- локальный payment имеет `status='succeeded'` и `paid_at is not null`;
- есть обработанный `payment.succeeded` webhook без ошибки;
- оплаченный период относится к `astrotype_plus_monthly`; действующий entitlement относится к тому же пользователю и локальному payment, покрывает проверяемый платный ресурс и заканчивается не позже оплаченного периода;
- `users.account_tier='plus'`;
- `GET /api/v1/billing/access` аутентифицированного smoke-пользователя возвращает `plus_active`;
- платный ресурс открывается тому же user id;
- backend не содержит reconciliation/mismatch ошибок для этого payment.

Если доступ активировался fallback-reconciliation, но автоматическая доставка не подтверждена, платёж подтверждён, однако webhook cutover не принят. Исправить доставку; повторный платёж — только после отдельного разрешения.

## 10. Аварийная остановка и rollback

### 10.1 Сначала остановить новые checkout

**Основной барьер:** установить `CHECKOUT_ENABLED=false` в `.env.production` и пересоздать backend (обычный restart не перечитывает `env_file`). Не трогать ключи, подписки, вебхуки и незавершённые операции. Пересоздать все реплики backend, если их больше одной. Текущая задача продления Celery — заглушка без записей/PSP; она не требует переключения для остановки checkout.

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --no-deps --force-recreate backend
```

**Резервный барьер:** если нужен немедленный стоп публичного checkout, сначала установить в `.env.production` `CHECKOUT_EDGE_BLOCK=true`, затем применить экстренный reload уже развёрнутого Caddyfile с правилом S17:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T -e CHECKOUT_EDGE_BLOCK=true caddy \
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T -e CHECKOUT_EDGE_BLOCK=true caddy \
  caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
```

`exec -e` влияет на текущую загрузку правил, но не на переменные уже созданного контейнера. Выполнить основной стоп и затем согласовать постоянную конфигурацию Caddy с `.env.production` через `up -d --no-deps caddy`; иначе при нештатном рестарте Caddy может загрузить прежнее значение. Если S17 Caddyfile ещё не активен, reload сам по себе не доказывает блокировку — сверить ответы по обоим путям.

**Проверка без новой оплаты:** с резервным правилом оба публичных `POST /api/v1/payments` и `POST /api/v1/subscriptions/checkout` дают `503 checkout_disabled` даже с пустым телом. Для проверки backend напрямую использовать действующую авторизацию и заведомо отсутствующие в каталоге идентификаторы (например `s17-disabled-probe` как `product_id` / `plan_code`): OFF даёт `503 checkout_disabled`, ON отклоняет неизвестный SKU/план без создания попытки. Независимо проверить публичный `POST /api/v1/payments/webhooks/yookassa` невалидным JSON (400), а с авторизацией — `GET /api/v1/billing/access` и `GET /api/v1/payments` (200), в том числе активный Plus. Локальная репетиция Caddy: `python3 scripts/smoke/checkout-edge-switch.py` (loopback и локальный образ, без выкладки).

**Повторное включение:** после сверки по §10.2 и отдельного разрешения установить `CHECKOUT_ENABLED=true`, пересоздать и проверить backend, затем вернуть `CHECKOUT_EDGE_BLOCK=false` в `.env.production`, пересоздать Caddy с этим значением и повторить безопасные route/read probes. Не переотправлять автоматически заявки, принятые или неопределённые до остановки: проверить их по ранее сохранённым идентификаторам у PSP. Переключатель не отменяет запросы, уже прошедшие допуск, и не возвращает деньги.

### 10.2 Сверить незавершённые операции

До отзыва ключа найти `pending`/`processing` платежи и сверить каждый с YooKassa. Не удалять `payments`, `payment_webhooks` или `entitlements` и не выдавать доступ по скриншоту/return URL.

### 10.3 Отозвать доступ

После reconciliation:

1. удалить/отключить webhook в кабинете, если его доставка вызывает инцидент;
2. отозвать скомпрометированный secret key и выпустить новый;
3. восстановить предыдущий env только если он заведомо безопасен и соответствует нужному магазину;
4. пересоздать backend и worker;
5. повторить health, credential и DB readback.

Нельзя переключать production UI обратно на тестовый магазин как пользовательский rollback: это создаст ложные checkout. Сначала checkout должен быть закрыт ingress/application kill switch.

## 11. Go/no-go checklist

### До deploy

- [ ] Боевой магазин активен.
- [ ] Боевые `shopId` и secret key получены и сохранены вне Git.
- [ ] Сценарий чеков/54-ФЗ письменно подтверждён.
- [ ] Закрыты S16 и S18; локально проверен S17; утверждена и отрепетирована ручная процедура S19. Изоляция legacy checkout и автосписаний от первого запуска проверена.
- [ ] В кабинете разрешены нужные способы оплаты.
- [ ] Оферта, возвраты и поддержка готовы.
- [ ] Snapshot, DB dump и env backup созданы.
- [ ] Назначены владелец cutover и оператор наблюдения.

### После deploy, до реального платежа

- [ ] Backend/worker/frontend/Caddy healthy.
- [ ] Без создания оплаты проверены оба барьера S17 и незаблокированный доступ по §10.1.
- [ ] YooKassa credential probe вернул HTTP 200.
- [ ] Webhook route probe вернул ожидаемый HTTP 400.
- [ ] В боевом кабинете зарегистрированы только `payment.succeeded` и `payment.canceled`.
- [ ] Согласованы smoke-user, платёж 999 RUB и последующий возврат/учёт.

### После реального платежа

- [ ] Provider payment: `succeeded`, `paid=true`, сумма и валюта совпадают.
- [ ] Local payment: `succeeded`, `paid_at` заполнен.
- [ ] Webhook сохранён и обработан.
- [ ] Оплаченный период Plus, entitlement и account tier принадлежат тому же user id; результат по чеку подтверждён.
- [ ] Billing access и платный ресурс проверены через UI/API.
- [ ] Ошибок reconciliation/mismatch нет.
- [ ] Результат, payment id и решение по возврату записаны в журнал запуска.

## 12. Официальные справочные материалы YooKassa

Перед фактическим cutover перепроверить пункты в актуальной документации и личном кабинете:

- переход в боевой режим: https://yookassa.ru/developers/payment-acceptance/testing-and-going-live/going-live
- быстрый старт и создание платежа: https://yookassa.ru/developers/payment-acceptance/getting-started/quick-start
- авторизация API: https://yookassa.ru/developers/using-api/authorization/basics
- входящие уведомления: https://yookassa.ru/developers/using-api/webhooks
- статусы платежа: https://yookassa.ru/developers/payment-acceptance/after-the-payment/payment-statuses
- способы оплаты: https://yookassa.ru/developers/payment-acceptance/payment-methods
- чеки по 54-ФЗ: https://yookassa.ru/developers/payment-acceptance/receipts/54fz/basics

Внешняя документация может меняться; личный кабинет боевого магазина остаётся источником фактически подключённых методов, ключей и уведомлений.
