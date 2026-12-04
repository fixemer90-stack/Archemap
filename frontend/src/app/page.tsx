import Link from "next/link";
import { PublicAnalytics } from "@/components/analytics/public-analytics";
import { HomeAcquisition } from "@/components/analytics/home-acquisition";
import {
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  MoonStar,
  Send,
  Sparkles,
} from "lucide-react";

import {
  ProductSurfaceCard,
  ProductSurfaceHero,
  ProductSurfaceShell,
  SurfaceActionRow,
  SurfaceEyebrow,
} from "@/components/product-surface";
import { Button } from "@/components/ui/button";

const steps = [
  {
    title: "Введите данные рождения",
    text: "Укажите дату, место и время, если знаете его.",
  },
  {
    title: "Мы рассчитаем карту",
    text: "Покажем карту рождения и объясним её главные особенности.",
  },
  {
    title: "Вы получите личный отчёт",
    text: "Разберитесь в своих реакциях, сильных сторонах и выборе.",
  },
];

const inside = [
  "натальная карта с понятными пояснениями",
  "главные напряжения и ресурсы карты",
  "разделы о характере, выборе, отношениях и работе",
  "короткие выводы рядом с развёрнутым текстом",
];

function ReportPreview() {
  return (
    <ProductSurfaceCard
      className="space-y-5 border-accent-gold bg-overlay"
      data-product-surface-preview="illustrative"
    >
      <div className="flex items-center justify-between gap-3 sm:gap-4">
        <div className="min-w-0">
          <p className="text-xs uppercase tracking-[0.28em] text-link">
            Пример структуры
          </p>
          <h2 className="mt-2 font-[family-name:var(--font-cormorant)] text-3xl font-semibold text-text-primary">
            Как выглядит личный портрет
          </h2>
        </div>
        <MoonStar className="h-7 w-7 shrink-0 text-accent-gold sm:h-8 sm:w-8" />
      </div>
      <p className="text-sm leading-[calc(24/14)] text-text-secondary">
        Это демонстрационный фрагмент интерфейса, а не готовый отчёт конкретного
        человека. Он показывает темп: краткая формула, затем объяснение, затем
        практический вывод.
      </p>
      <div className="rounded-3xl border border-border-default bg-surface-subtle p-5">
        <p className="text-xs uppercase tracking-[0.24em] text-accent-gold">
          Главный мотив
        </p>
        <p className="mt-3 font-[family-name:var(--font-cormorant)] text-2xl leading-tight text-text-primary">
          Сначала понять внутренний ритм, потом выбирать форму действия.
        </p>
        <p className="mt-4 text-sm leading-[calc(24/14)] text-text-secondary">
          Отчёт не навешивает ярлык. Он показывает, какие части карты тянут к
          самостоятельности, где нужна опора на других и как это проявляется в
          обычных решениях.
        </p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        {inside.map((item) => (
          <div
            key={item}
            className="flex items-start gap-3 rounded-2xl border border-border-default bg-surface-subtle p-3 text-sm text-text-secondary"
          >
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-accent-gold" />
            <span>{item}</span>
          </div>
        ))}
      </div>
    </ProductSurfaceCard>
  );
}

export default function HomePage() {
  return (
    <ProductSurfaceShell className="[overflow-wrap:anywhere]">
      <header className="mb-4 flex flex-wrap items-center justify-between gap-x-2 gap-y-1 rounded-[24px] border border-border-default bg-surface-subtle px-3 py-2 sm:mb-7 sm:rounded-full sm:px-5 sm:py-3 sm:backdrop-blur-xl">
        <Link
          href="/"
          className="font-[family-name:var(--font-cormorant)] text-xl font-semibold text-text-primary"
        >
          Astrotype
        </Link>
        <nav
          aria-label="Вход и регистрация"
          className="flex min-w-0 flex-wrap items-center gap-1 max-sm:[&>*]:h-auto max-sm:[&>*]:whitespace-normal sm:gap-2"
        >
          <Button
            variant="ghost"
            asChild
            className="text-text-secondary max-sm:min-h-11 max-sm:min-w-11 max-sm:px-2"
          >
            <a href="/login">Войти</a>
          </Button>
          <Button asChild className="max-sm:min-h-11 max-sm:px-3">
            <a href="/register">Регистрация</a>
          </Button>
        </nav>
      </header>

      <div className="space-y-7">
        <ProductSurfaceHero
          eyebrow="Astrotype · натальный портрет"
          title={<>Не гороскоп. Личный отчёт по вашей карте рождения.</>}
          lead={
            <>
              Astrotype соединяет данные рождения, точный расчёт карты и мягкий
              человеческий текст, чтобы показать ваш внутренний ритм без ярлыков
              и мистического тумана.
            </>
          }
          aside={<ReportPreview />}
        >
          <SurfaceActionRow>
            <Button asChild size="lg">
              <a href="/register">
                Построить свой отчёт
                <ArrowRight className="h-4 w-4" />
              </a>
            </Button>
            <Button variant="outline" asChild size="lg">
              <a href="/login">У меня уже есть аккаунт</a>
            </Button>
          </SurfaceActionRow>
        </ProductSurfaceHero>

        <section
          id="report-structure"
          aria-labelledby="report-structure-heading"
          className="border-y border-border-default py-6 sm:py-8"
        >
          <h2
            id="report-structure-heading"
            className="mb-6 font-[family-name:var(--font-cormorant)] text-[clamp(1.75rem,4vw,2.5rem)] leading-tight font-semibold text-text-primary"
          >
            Как это работает
          </h2>
          <ol role="list" className="grid lg:grid-cols-3">
            {steps.map((step, index) => (
              <li
                key={step.title}
                className="relative grid min-w-0 grid-cols-[2.5rem_minmax(0,1fr)] items-start gap-x-4 pb-6 after:pointer-events-none after:absolute after:start-5 after:top-10 after:bottom-0 after:border-s after:border-border-default after:content-[''] last:pb-0 last:after:hidden lg:grid-cols-1 lg:grid-rows-[2.5rem_auto] lg:gap-y-4 lg:pb-0 lg:pe-8 lg:after:start-10 lg:after:end-0 lg:after:top-5 lg:after:bottom-auto lg:after:border-s-0 lg:after:border-t lg:last:pe-0"
              >
                <span
                  aria-hidden="true"
                  className="grid size-10 place-items-center rounded-full border border-accent-gold/40 bg-accent-gold-soft text-base leading-none font-semibold text-accent-gold"
                >
                  {index + 1}
                </span>
                <div className="min-w-0 pt-1.5 lg:pt-0">
                  <h3 className="text-lg leading-snug font-semibold text-text-primary">
                    {step.title}
                  </h3>
                  <p className="mt-1.5 max-w-[34ch] text-base leading-relaxed text-text-secondary">
                    {step.text}
                  </p>
                </div>
              </li>
            ))}
          </ol>
        </section>

        <section className="grid gap-5 lg:grid-cols-[0.9fr_1.1fr]">
          <ProductSurfaceCard className="space-y-4">
            <SurfaceEyebrow>Что вы получаете</SurfaceEyebrow>
            <h2 className="font-[family-name:var(--font-cormorant)] text-[clamp(1.5rem,7vw,2.25rem)] font-semibold text-text-primary sm:text-4xl">
              Отчёт, к которому можно возвращаться
            </h2>
            <p className="text-sm leading-[2] text-text-secondary">
              Это не карточка с одним ответом. Внутри — карта, ключевые темы,
              подробные разделы и спокойные вопросы, которые помогают увидеть
              себя точнее.
            </p>
          </ProductSurfaceCard>
          <ProductSurfaceCard className="grid gap-4 sm:grid-cols-2">
            {[
              "расчётный слой без догадок",
              "смысловая формула карты",
              "развёрнутый портрет личности",
              "практические выводы без давления",
            ].map((item) => (
              <div key={item} className="rounded-2xl bg-surface-subtle p-4">
                <Sparkles className="mb-3 h-5 w-5 text-accent-gold" />
                <p className="text-sm leading-[calc(24/14)] text-text-secondary">
                  {item}
                </p>
              </div>
            ))}
          </ProductSurfaceCard>
        </section>
      </div>
      <footer
        aria-label="Ссылки Astrotype"
        className="mt-8 border-t border-border-default py-4"
      >
        <Button
          variant="ghost"
          asChild
          className="h-auto min-h-11 max-w-full whitespace-normal text-text-secondary"
        >
          <a
            href="https://t.me/bezpolisa"
            target="_blank"
            rel="noopener noreferrer"
          >
            <Send aria-hidden="true" className="h-4 w-4" />
            Канал автора в Telegram
          </a>
        </Button>
        <details className="group/privacy mt-1">
          <summary className="flex min-h-11 w-fit max-w-full cursor-pointer list-none items-center gap-2 rounded-md px-3 text-sm text-text-secondary hover:text-text-primary focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none [&::-webkit-details-marker]:hidden">
            Настройки приватности
            <ChevronDown
              aria-hidden="true"
              className="size-4 shrink-0 group-open/privacy:rotate-180"
            />
          </summary>
          <div className="mt-2 max-w-xl space-y-4 rounded-xl border border-border-default bg-surface-subtle p-4">
            <HomeAcquisition />
            <PublicAnalytics />
          </div>
        </details>
      </footer>
    </ProductSurfaceShell>
  );
}
