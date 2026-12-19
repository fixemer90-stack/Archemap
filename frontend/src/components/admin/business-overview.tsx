"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { ApiError } from "@/lib/api-client";
import {
  getAdminBusinessOverview,
  getAdminTarotHealth,
  type AdminBusinessOverview,
  type AdminTarotHealth,
  type BusinessDateRange,
} from "@/lib/api/admin-business";
import styles from "./business-overview.module.css";

type OverviewState =
  | { kind: "loading" | "unauthenticated" | "denied" | "error" }
  | { kind: "ready"; overview: AdminBusinessOverview };

type Money = AdminBusinessOverview["live_cash_received"];

const number = new Intl.NumberFormat("ru-RU");
const moscowDate = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Europe/Moscow",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

function dateRange(from: string, through: string): BusinessDateRange | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(from) || !/^\d{4}-\d{2}-\d{2}$/.test(through))
    return null;
  const end = new Date(`${through}T00:00:00Z`);
  end.setUTCDate(end.getUTCDate() + 1);
  const days = (end.getTime() - Date.parse(`${from}T00:00:00Z`)) / 86_400_000;
  if (!(days >= 1)) return null;
  return { from, toExclusive: end.toISOString().slice(0, 10) };
}
const percent = new Intl.NumberFormat("ru-RU", {
  style: "percent",
  maximumFractionDigits: 2,
});
const coverageLabels = {
  unavailable: "Покрытие недоступно",
  stale: "Данные устарели",
  observed: "Данные наблюдаются",
};
const activationLabels = {
  available: "Нет данных",
  insufficient_history: "7 дней наблюдения ещё не прошли",
  no_data: "Нет регистраций в когорте",
  unavailable: "Нет данных",
};
const plusLabels = {
  unavailable: "Нет данных",
  partial: "Неполное покрытие платных периодов",
  observed: "Подтверждённые платные периоды",
};

function count(value: number | null) {
  return value === null ? "Нет данных" : number.format(value);
}

function activationRate({
  rate,
  status,
}: AdminBusinessOverview["activation_d7"]) {
  if (status !== "available" || rate === null) return activationLabels[status];
  const share = Number(rate);
  if (share > 0 && share < 0.0001) return "< 0,01 %";
  if (share < 1 && share > 0.9999) return "> 99,99 %";
  return percent.format(share);
}

function money(buckets: Money, emptyLabel: string) {
  if (buckets === null) return "Нет данных";
  if (buckets.length === 0) return emptyLabel;
  return (
    <ul className={styles.amounts} role="list">
      {buckets.map(({ currency, amount }) => (
        <li key={currency}>
          {amount} {currency}
        </li>
      ))}
    </ul>
  );
}

function MetricGroup({
  title,
  note,
  metrics,
}: {
  title: string;
  note?: string;
  metrics: (readonly [label: string, value: ReactNode])[];
}) {
  return (
    <section className={styles.card}>
      <h2>{title}</h2>
      {note && <p className={styles.muted}>{note}</p>}
      <dl className={styles.metrics}>
        {metrics.map(([label, value]) => (
          <div className={styles.metric} key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function TarotHealth() {
  const [snapshot, setSnapshot] = useState<AdminTarotHealth | null | undefined>(
    undefined,
  );
  const inFlight = useRef<Promise<AdminTarotHealth> | null>(null);
  useEffect(() => {
    let active = true;
    inFlight.current ??= getAdminTarotHealth();
    void inFlight.current.then(
      (data) => {
        if (active) setSnapshot(data);
      },
      () => {
        if (active) setSnapshot(null);
      },
    );
    return () => {
      active = false;
    };
  }, []);

  if (!snapshot) {
    return (
      <section className={styles.card}>
        <h2>Нейротаро</h2>
        <p role="status" className={styles.muted}>
          {snapshot === undefined
            ? "Загружаем состояние Нейротаро…"
            : "Мониторинг Нейротаро недоступен."}
        </p>
      </section>
    );
  }

  const moscowTime = new Intl.DateTimeFormat("ru-RU", {
    timeZone: "Europe/Moscow",
    dateStyle: "medium",
    timeStyle: "short",
  });
  return (
    <MetricGroup
      title="Нейротаро"
      note={`Последние 24 часа и очередь на ${moscowTime.format(new Date(snapshot.as_of))} (МСК). Фильтр дат не применяется. Учитываются сохранённые записи; повторные попытки считаются отдельно.`}
      metrics={[
        ["Карты дня за 24 ч", count(snapshot.daily_created)],
        ["Расклады на вопрос за 24 ч", count(snapshot.question_created)],
        ["Успешные попытки за 24 ч", count(snapshot.ready_attempts)],
        ["Ошибки за 24 ч", count(snapshot.failed_attempts)],
        ["Из них с неизвестным исходом", count(snapshot.unknown_outcomes)],
        ["В очереди сейчас", count(snapshot.queued)],
        ["Из них ожидают больше 5 минут", count(snapshot.overdue_queued)],
        ["В обработке сейчас", count(snapshot.running)],
        [
          "Из них с истёкшим или отсутствующим сроком обработки",
          count(snapshot.expired_leases),
        ],
      ]}
    />
  );
}

function ProductFunnel({
  funnel,
}: {
  funnel: NonNullable<AdminBusinessOverview["product_funnel"]>;
}) {
  const total = (value: number | null | undefined) =>
    value === undefined ? "Не передано" : count(value);

  return (
    <MetricGroup
      title="Продуктовая воронка"
      note="Подсчёт по сохранённым данным: за всё время или по выбранным датам. Браузеры учитываются с согласия; это не число людей."
      metrics={[
        ["Уникальные браузеры", total(funnel.unique_visitors)],
        ["Успешные регистрации", total(funnel.registrations)],
        ["Созданные натальные карты", total(funnel.charts_created)],
        ["Полностью сформированные отчёты", total(funnel.reports_ready)],
        ["Первые открытия отчётов", total(funnel.reports_opened)],
        ["Действия в отчётах", total(funnel.report_interactions)],
      ]}
    />
  );
}

function OverviewDetails({
  overview,
  filtered,
}: {
  overview: AdminBusinessOverview;
  filtered: boolean;
}) {
  const {
    timezone,
    coverage,
    registrations,
    landing_documents: landing,
    activation_d7: activation,
    checkout_outcomes: outcomes,
    payments,
    paid_plus: plus,
    reports,
  } = overview;
  const dateTime = new Intl.DateTimeFormat("ru-RU", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: timezone,
  });
  const cohortDate = new Intl.DateTimeFormat("ru-RU", {
    dateStyle: "medium",
    timeZone: "UTC",
  });
  const time = (value: string | null) =>
    value === null ? (
      "Нет данных"
    ) : (
      <time dateTime={value}>{dateTime.format(new Date(value))}</time>
    );
  const cohortTime = (value: string) => (
    <time dateTime={value}>{cohortDate.format(new Date(value))}</time>
  );
  const cash = overview.live_cash_received;
  const cashNotes = [
    coverage.status !== "unavailable" && !coverage.window_complete
      ? "Неполное покрытие периода."
      : null,
    payments.unknown !== null && payments.unknown > 0
      ? "Есть платежи с неизвестным режимом."
      : null,
  ].filter(Boolean);

  return (
    <>
      <section className={styles.coverage} aria-labelledby="overview-coverage">
        <div>
          <h2 id="overview-coverage">Период и покрытие</h2>
          <p className={styles.badge} data-status={coverage.status}>
            {coverageLabels[coverage.status]}
          </p>
          {!coverage.window_complete && (
            <p className={styles.muted}>
              Покрытие периода неполное. Отсутствие данных не означает ноль.
            </p>
          )}
        </div>
        <dl className={styles.period}>
          <div>
            <dt>Период · {timezone}</dt>
            <dd>
              {filtered ? (
                <>
                  {time(overview.window_from)} — {time(overview.window_to)}{" "}
                  <span className={styles.muted}>(конец не включён)</span>
                </>
              ) : (
                "Всё время"
              )}
            </dd>
          </div>
          <div>
            <dt>Срез на</dt>
            <dd>{time(overview.as_of)}</dd>
          </div>
          <div>
            <dt>Последняя запись</dt>
            <dd>{time(coverage.latest_recorded_at)}</dd>
          </div>
          <div>
            <dt>Начало покрытия</dt>
            <dd>{time(coverage.since)}</dd>
          </div>
        </dl>
      </section>
      <div className={styles.grid}>
        <div className={styles.column}>
          {overview.product_funnel && (
            <ProductFunnel funnel={overview.product_funnel} />
          )}
          <MetricGroup
            title="Загрузки главной"
            note="Только учтённые HTML-ответы сервера на открытие astrotype.ru. Открытия из кеша браузера без запроса к серверу не учитываются. Покрытие не подтверждено; это не число посетителей."
            metrics={[["Учтённые загрузки", count(landing?.observed ?? null)]]}
          />
          <MetricGroup
            title="Регистрации"
            note="Итог по базе аккаунтов за выбранный период; удалённые не учитываются. Способы регистрации и подтверждения email — по отдельным событиям."
            metrics={[
              ["Создано аккаунтов", count(overview.accounts_created ?? null)],
              ["По email", count(registrations.email)],
              ["Через внешний аккаунт", count(registrations.oauth)],
              ["Способ неизвестен", count(registrations.unknown)],
              ["Подтверждения email", count(overview.verified)],
            ]}
          />
          <MetricGroup
            title="Активация за 7 дней"
            note="Доля зарегистрированных, получивших рабочий базовый расчёт в первые 7 дней. Доля доступна после окончания наблюдения для всей когорты."
            metrics={[
              [
                "Даты регистрации",
                <>
                  {cohortTime(activation.cohort_from)} —{" "}
                  {cohortTime(activation.cohort_to)} (конец не включён)
                </>,
              ],
              ["Доля активации", activationRate(activation)],
              ["Завершено наблюдение", count(activation.mature_count)],
              ["Ещё наблюдаются", count(activation.immature_count)],
              [
                "Активировались среди завершивших наблюдение",
                count(activation.activated_count),
              ],
            ]}
          />
          <MetricGroup
            title="Формирование отчётов"
            note="Запросы и результаты учитываются по дате каждого события. Доставка и прочтение отчётов не отслеживаются в этом обзоре."
            metrics={[
              ["Принятые запросы", count(reports.requested)],
              ["Готовые отчёты", count(reports.ready)],
              ["Частично готовые отчёты", count(reports.partial)],
              ["Ошибки формирования", count(reports.failed)],
            ]}
          />
          <TarotHealth />
        </div>
        <div className={styles.column}>
          <MetricGroup
            title="Исходы начатых оплат"
            note="Текущий статус оплат, начатых за выбранный период. Подтверждение здесь не означает реальное денежное поступление."
            metrics={[
              ["Начатые оплаты", count(overview.checkouts)],
              ["Ожидают завершения", count(outcomes.pending)],
              ["Не завершились оплатой", count(outcomes.failed)],
              ["Оплата подтверждена", count(outcomes.confirmed)],
              ["Исход неизвестен", count(outcomes.unknown)],
            ]}
          />
          <MetricGroup
            title="Платежи и возвраты"
            note="Суммы отражают только реальные поступления, отдельно по валютам. Тестовые платежи не учитываются в суммах."
            metrics={[
              ["Реальные платежи", count(payments.live)],
              ["Тестовые платежи", count(payments.test)],
              ["Режим неизвестен", count(payments.unknown)],
              [
                "Получено",
                <>
                  {money(cash, "Нет реальных поступлений")}
                  {cash === null && cashNotes.length > 0 && (
                    <>
                      {" "}
                      <span className={styles.muted}>
                        {cashNotes.join(" ")}
                      </span>
                    </>
                  )}
                </>,
              ],
              [
                "Подтверждённые возвраты",
                money(overview.live_refunds, "Нет подтверждённых возвратов"),
              ],
            ]}
          />
          <MetricGroup
            title="Платный Plus"
            note="Действующие оплаченные периоды на дату среза, а не количество платежей за период."
            metrics={[
              ["Активные платные доступы", count(plus.active)],
              ...(plus.status === "partial"
                ? [
                    [
                      "Подтверждённый минимум",
                      count(plus.proven_active),
                    ] as const,
                  ]
                : []),
              ["Покрытие", plusLabels[plus.status]],
              ["Ежемесячная регулярная выручка (MRR)", "Не подтверждена"],
            ]}
          />
        </div>
      </div>
      <p className={styles.footnote}>
        Оценочные затраты не входят в этот обзор.
      </p>
    </>
  );
}

export function BusinessOverview() {
  const [state, setState] = useState<OverviewState>({ kind: "loading" });
  const [request, setRequest] = useState<{
    attempt: number;
    range?: BusinessDateRange;
  }>({ attempt: 0 });
  const [latestDay, setLatestDay] = useState("");
  const [invalidRange, setInvalidRange] = useState(false);
  const filterForm = useRef<HTMLFormElement>(null);
  const inFlight = useRef<{
    attempt: number;
    result: Promise<AdminBusinessOverview>;
  } | null>(null);

  useEffect(() => {
    let current = true;
    if (inFlight.current?.attempt !== request.attempt) {
      inFlight.current = {
        attempt: request.attempt,
        result: getAdminBusinessOverview(request.range),
      };
    }
    inFlight.current.result.then(
      (overview) => {
        if (current) {
          setLatestDay(moscowDate.format(new Date(overview.as_of)));
          setState({ kind: "ready", overview });
        }
      },
      (error: unknown) => {
        if (!current) return;
        if (error instanceof ApiError && error.status === 401) {
          setState({ kind: "unauthenticated" });
        } else if (error instanceof ApiError && error.status === 403) {
          setState({ kind: "denied" });
        } else {
          setState({ kind: "error" });
        }
      },
    );
    return () => {
      current = false;
    };
  }, [request]);

  const busy = state.kind === "loading";
  const canReload =
    state.kind === "error" ||
    state.kind === "ready" ||
    (busy && request.attempt > 0);

  function load(range?: BusinessDateRange) {
    if (busy) return;
    setInvalidRange(false);
    setState({ kind: "loading" });
    setRequest((previous) => ({ attempt: previous.attempt + 1, range }));
  }

  return (
    <div className={styles.shell}>
      <main className={styles.page}>
        <Link className={styles.link} href="/dashboard" prefetch={false}>
          В личный кабинет
        </Link>
        <header className={styles.header}>
          <div>
            <p className={styles.eyebrow}>Администрирование</p>
            <h1>Бизнес-обзор</h1>
            <p className={styles.muted}>
              Регистрации, активация, платежи и формирование отчётов.
            </p>
          </div>
          {canReload && (
            <button
              type="button"
              className={styles.button}
              aria-disabled={busy}
              onClick={() => load(request.range)}
            >
              {busy
                ? "Загружаем…"
                : state.kind === "ready"
                  ? "Обновить данные"
                  : "Повторить запрос"}
            </button>
          )}
        </header>
        {latestDay &&
          state.kind !== "unauthenticated" &&
          state.kind !== "denied" && (
            <form
              ref={filterForm}
              className="mb-4 flex flex-wrap items-end gap-3"
              aria-label="Выбор периода по Москве"
              onChange={() => setInvalidRange(false)}
              onSubmit={(event) => {
                event.preventDefault();
                if (busy) return;
                const fields = new FormData(event.currentTarget);
                const through = String(fields.get("through"));
                const range = dateRange(String(fields.get("from")), through);
                if (!range || through > latestDay) setInvalidRange(true);
                else load(range);
              }}
            >
              {[
                ["from", "С даты"],
                ["through", "По дату включительно"],
              ].map(([name, label]) => (
                <label
                  key={name}
                  className="grid min-w-0 gap-1 text-text-secondary"
                >
                  {label}
                  <input
                    type="date"
                    name={name}
                    max={latestDay}
                    required
                    className="min-h-11 max-w-full rounded-lg border border-border-default bg-surface-elevated px-2 text-text-primary focus-visible:outline-2 focus-visible:outline-focus-ring"
                  />
                </label>
              ))}
              <button
                type="submit"
                className={styles.button}
                aria-disabled={busy}
              >
                Показать период
              </button>
              {request.range && (
                <button
                  type="button"
                  className={styles.button}
                  aria-disabled={busy}
                  onClick={() => {
                    if (busy) return;
                    filterForm.current?.reset();
                    load();
                  }}
                >
                  Всё время
                </button>
              )}
              {invalidRange && (
                <p role="alert" className="basis-full">
                  Выберите корректный диапазон дат, не позднее сегодняшней даты
                  по Москве.
                </p>
              )}
            </form>
          )}
        {busy && (
          <p role="status" className={styles.notice}>
            Загружаем бизнес-показатели…
          </p>
        )}
        {state.kind === "unauthenticated" && (
          <div className={styles.notice}>
            <p role="alert">Войдите, чтобы открыть бизнес-обзор.</p>
            <Link
              className={styles.link}
              href="/login?next=%2Fadmin%2Fbusiness"
              prefetch={false}
            >
              Войти
            </Link>
          </div>
        )}
        {state.kind === "denied" && (
          <p role="alert" className={styles.notice}>
            Нет доступа. Бизнес-обзор доступен только администраторам.
          </p>
        )}
        {state.kind === "error" && (
          <p role="alert" className={styles.notice}>
            Данные недоступны. Повторите запрос позже.
          </p>
        )}
        {state.kind === "ready" && (
          <OverviewDetails
            overview={state.overview}
            filtered={Boolean(request.range)}
          />
        )}
      </main>
    </div>
  );
}
