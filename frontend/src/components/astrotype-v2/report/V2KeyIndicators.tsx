import type { V2ChartIndicatorViewModel } from "@/lib/astrotype-v2/report-view-model";
import { formatValue } from "./format";
import { V2GlossaryTerm } from "./V2GlossaryText";

interface V2KeyIndicatorsProps {
  fromFacts?: boolean;
  indicators: {
    ascendant?: V2ChartIndicatorViewModel;
    mc?: V2ChartIndicatorViewModel;
    ascendantRuler?: V2ChartIndicatorViewModel;
  };
}

export function V2KeyIndicators({
  fromFacts = false,
  indicators,
}: V2KeyIndicatorsProps) {
  const items = [
    [
      "Асцендент",
      formatIndicator(indicators.ascendant),
      "первый дом, внешний стиль контакта и первичная реакция на мир",
    ],
    [
      "MC",
      formatIndicator(indicators.mc),
      "верх карты, публичная траектория и способ проявляться в деле",
    ],
    [
      "Управитель ASC",
      formatAscRuler(indicators.ascendantRuler),
      "как энергия асцендента уходит в действие, границы и партнёрство",
    ],
  ] as const;

  const visible = items.filter(
    ([, primary]) => !fromFacts || (primary && primary !== "—"),
  );
  if (!visible.length) return null;
  return (
    <section
      data-v2-calculation-block="key_indicators"
      className="mt-4 space-y-4"
    >
      <div className="grid gap-3 md:grid-cols-3 [&>:only-child]:col-span-full">
        {visible.map(([label, primary, secondary]) => (
          <div
            key={label}
            className="rounded-[17px] border border-border-default bg-surface-subtle p-[13px]"
          >
            <div className="text-[15px] font-semibold text-warning">
              {label === "Асцендент" ||
              label === "MC" ||
              label === "Управитель ASC" ? (
                <V2GlossaryTerm term={label} />
              ) : (
                label
              )}
            </div>
            <div className="mt-2 text-[18px] font-semibold leading-tight text-text-primary">
              {formatValue(primary)}
            </div>
            <div className="mt-2 text-[12px] leading-[1.45] text-text-muted">
              {formatValue(secondary)}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

function formatIndicator(indicator?: V2ChartIndicatorViewModel): string {
  if (!indicator) return "—";
  const parts = [indicator.sign, indicator.degreeLabel].filter(Boolean);
  return parts.join(" · ");
}

function formatAscRuler(indicator?: V2ChartIndicatorViewModel): string {
  if (!indicator) return "—";
  const position = indicator.position;
  const sign = position?.sign;
  const house = position?.houseNumber
    ? `${position.houseNumber} дом`
    : undefined;
  return [indicator.planet, sign ? `в ${sign}` : undefined, house]
    .filter(Boolean)
    .join(" ");
}
