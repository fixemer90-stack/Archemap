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
    title: "Данные рождения",
    text: "Вы вводите дату, время и место рождения. Если точного времени нет, интерфейс покажет, где точность будет ниже.",
  },
  {
    title: "Расчёт карты",
    text: "Система строит положения планет, домов, аспектов и балансы — сначала фактический слой, потом смысловая сборка.",
  },
  {
    title: "Личный отчёт",
    text: "Вы получаете связный портрет: как устроены ваши реакции, энергия, фокус внимания и зрелый способ опираться на себя.",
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

        <section className="grid gap-5 lg:grid-cols-3" id="report-structure">
          {steps.map((step, index) => (
            <ProductSurfaceCard key={step.title} className="space-y-4">
              <div className="flex h-10 w-10 items-center justify-center rounded-full bg-[var(--hero-background)] text-sm font-semibold text-text-primary">
                {index + 1}
              </div>
              <h2 className="font-[family-name:var(--font-cormorant)] text-2xl font-semibold text-text-primary">
                {step.title}
              </h2>
              <p className="text-sm leading-[2] text-text-secondary">
                {step.text}
              </p>
            </ProductSurfaceCard>
          ))}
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
