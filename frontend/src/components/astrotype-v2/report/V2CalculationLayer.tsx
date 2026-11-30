import type { V2CalculationLayerViewModel } from "@/lib/astrotype-v2/report-view-model";
import styles from "@/components/report/reader-layout.module.css";
import { V2AspectNetwork } from "./V2AspectNetwork";
import { V2BalanceBars } from "./V2BalanceBars";
import { V2CalculationMatrix } from "./V2CalculationMatrix";
import { V2HouseEmphasis } from "./V2HouseEmphasis";
import { V2KeyAspectsTable } from "./V2KeyAspectsTable";
import { V2KeyIndicators } from "./V2KeyIndicators";
import { V2PlanetPositionsTable } from "./V2PlanetPositionsTable";

interface V2CalculationLayerProps {
  layer: V2CalculationLayerViewModel;
}

export function V2CalculationLayer({ layer }: V2CalculationLayerProps) {
  return (
    <section
      id="self-calculation"
      tabIndex={-1}
      data-v2-reader-block="calculation_layer"
      className={`${styles.anchor} space-y-[18px] text-text-primary`}
    >
      <header className="rounded-[22px] border border-border-default [background:var(--hero-background)] p-5 shadow-elevated md:p-6">
        <div className="text-[13px] font-semibold uppercase tracking-[0.08em] text-accent-gold">
          Расчётная основа
        </div>
        <h2 className="mt-3 text-[21px] font-semibold text-text-primary md:text-[28px]">
          Карта и ключевые показатели
        </h2>
        <V2KeyIndicators indicators={layer.keyIndicators} />
      </header>
      <div className="grid items-start gap-[18px] 2xl:grid-cols-12">
        <div className="min-w-0 2xl:col-span-8">
          <V2PlanetPositionsTable positions={layer.planetPositions} />
        </div>
        <div className="min-w-0 2xl:col-span-4">
          <V2BalanceBars balanceBars={layer.balanceBars} />
        </div>
      </div>
      <div className="grid items-start gap-[18px] xl:grid-cols-12">
        <div className="min-w-0 w-full xl:col-span-6">
          <V2HouseEmphasis houseEmphasis={layer.houseEmphasis} />
        </div>
        <div className="min-w-0 w-full xl:col-span-6">
          <V2AspectNetwork network={layer.aspectNetwork} />
        </div>
      </div>
      <V2KeyAspectsTable
        selectedAspects={layer.selectedAspects}
        remainingAspects={layer.remainingAspects}
      />
      <V2CalculationMatrix
        matrix={layer.calculationMatrix}
        aspects={layer.keyAspects}
      />
    </section>
  );
}
