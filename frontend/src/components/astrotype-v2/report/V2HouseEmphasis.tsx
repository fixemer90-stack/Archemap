import type { V2HouseEmphasisBarViewModel } from "@/lib/astrotype-v2/report-view-model";
import styles from "@/components/report/reader-layout.module.css";
import { percentWidth } from "./format";

interface V2HouseEmphasisProps {
  fromFacts?: boolean;
  houseEmphasis: {
    bars: V2HouseEmphasisBarViewModel[];
    topHouses: V2HouseEmphasisBarViewModel[];
  };
}

const HOUSE_META: Record<number, { name: string; description: string }> = {
  1: {
    name: "Личность и старт",
    description: "внешний образ, тело, импульс к действию",
  },
  2: {
    name: "Ресурсы и опора",
    description: "деньги, ценности, устойчивость, телесная база",
  },
  3: {
    name: "Обучение и среда",
    description: "контакты, речь, повседневное мышление",
  },
  4: { name: "Дом и корни", description: "семья, база, внутренний фундамент" },
  5: {
    name: "Творчество и выражение",
    description: "игра, сцена, романтика, дети",
  },
  6: {
    name: "Режим и служение",
    description: "здоровье, рутина, рабочий процесс",
  },
  7: {
    name: "Отношения и партнёрство",
    description: "пары, договоры, зеркало другого человека",
  },
  8: {
    name: "Обмен и кризисы",
    description: "общие ресурсы, трансформация, глубина",
  },
  9: {
    name: "Смысл и горизонт",
    description: "образование, мировоззрение, путешествия, вера",
  },
  10: {
    name: "Статус и реализация",
    description: "карьера, репутация, способ проявиться в мире",
  },
  11: {
    name: "Сообщества и будущее",
    description: "друзья, группы, проекты, дальняя цель",
  },
  12: {
    name: "Подсознание и завершение",
    description: "изоляция, внутренние циклы, отпускание",
  },
};

export function V2HouseEmphasis({
  fromFacts = false,
  houseEmphasis,
}: V2HouseEmphasisProps) {
  const max =
    Math.max(
      fromFacts ? 0 : 1,
      ...houseEmphasis.bars.map((bar) => bar.accentWeight),
    ) || 1;
  const topHouses = [...houseEmphasis.bars]
    .filter((bar) => !fromFacts || bar.accentWeight > 0)
    .sort(
      (a, b) =>
        b.accentWeight - a.accentWeight || a.houseNumber - b.houseNumber,
    )
    .slice(0, 4);

  return (
    <section
      data-v2-calculation-block="house_emphasis"
      className="w-full rounded-[22px] border border-border-default [background:var(--hero-background)] p-5 shadow-elevated [@media(max-width:360px)]:p-3.5"
    >
      <h3 className="mb-[14px] text-[21px] font-semibold leading-tight text-text-primary">
        Акцент домов
      </h3>
      <p className="mb-3 text-[15px] leading-[1.5] text-text-secondary">
        {fromFacts ? (
          "Высота столбца показывает, сколько планет находится в доме по сравнению с самым заполненным домом."
        ) : (
          <>
            Высота столбца показывает относительную насыщенность дома планетами
            с весами. Самый высокий столбец — главный акцент карты; остальные
            сравниваются с ним.
          </>
        )}
      </p>

      <div
        aria-hidden="true"
        className="mt-[14px] flex h-[clamp(9rem,28vw,13.75rem)] items-end gap-[3px] border-b border-border-default pb-2 sm:gap-[10px]"
      >
        {houseEmphasis.bars.map((bar) => {
          const value = (bar.accentWeight / max) * 100;
          return (
            <div
              key={bar.houseNumber}
              className="flex min-w-0 flex-1 flex-col items-stretch self-stretch"
            >
              <div
                className="relative min-h-0 flex-1 overflow-hidden rounded-t-[10px]"
                style={{ background: "var(--chart-fill-track)" }}
              >
                <span
                  data-house-fill={bar.houseNumber}
                  data-chart-fill="house"
                  className="absolute inset-x-0 bottom-0 block rounded-t-[10px]"
                  style={{
                    height: fromFacts ? `${value}%` : percentWidth(value),
                    backgroundImage:
                      "linear-gradient(180deg, var(--chart-fill-bar-start), var(--chart-fill-bar-end))",
                  }}
                />
              </div>
              <b
                data-house-label={bar.houseNumber}
                className="mt-2 text-center text-[12px] font-extrabold text-text-primary"
              >
                {bar.houseNumber}
              </b>
            </div>
          );
        })}
      </div>

      <details className="mt-3 border-b border-border-default text-text-secondary">
        <summary className={styles.summary}>Значения по домам</summary>
        <dl className="grid grid-cols-2 gap-3 pb-3 sm:grid-cols-3">
          {houseEmphasis.bars.map((bar) => (
            <div key={bar.houseNumber}>
              <dt>{bar.houseNumber} дом</dt>
              <dd>{Math.round((bar.accentWeight / max) * 100)}%</dd>
            </div>
          ))}
        </dl>
      </details>
      <div className="mt-[18px] grid gap-2 md:grid-cols-2">
        {topHouses.map((bar) => (
          <div
            key={bar.houseNumber}
            className="grid min-h-[78px] min-w-0 grid-cols-[minmax(42px,max-content)_minmax(0,1fr)] items-start gap-[10px] rounded-[13px] border border-border-default bg-surface-subtle p-[10px] [@media(max-width:360px)]:grid-cols-1 [@media(max-width:360px)]:gap-1"
          >
            <div className="font-extrabold whitespace-nowrap text-accent-gold">
              {bar.houseNumber} дом
            </div>
            <div className="min-w-0">
              <span className="block wrap-break-word text-text-primary">
                {HOUSE_META[bar.houseNumber]?.name ?? bar.sign}
              </span>
              <span className="block text-[12px] leading-[1.5] wrap-break-word text-text-secondary">
                {HOUSE_META[bar.houseNumber]?.description ?? `знак ${bar.sign}`}
              </span>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
