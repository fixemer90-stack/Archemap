import type { ReactNode, Ref } from "react";
import type { V2CalculationLayerViewModel } from "@/lib/astrotype-v2/report-view-model";
import styles from "@/components/report/reader-layout.module.css";
import { V2AspectNetwork } from "./V2AspectNetwork";
import { V2BalanceBars, hasBalanceBars } from "./V2BalanceBars";
import { V2CalculationMatrix } from "./V2CalculationMatrix";
import { V2HouseEmphasis } from "./V2HouseEmphasis";
import { V2KeyAspectsTable } from "./V2KeyAspectsTable";
import { V2KeyIndicators } from "./V2KeyIndicators";
import { V2PlanetPositionsTable } from "./V2PlanetPositionsTable";

interface V2CalculationLayerProps {
  layer: V2CalculationLayerViewModel;
  fromFacts?: boolean;
  anchorRef?: Ref<HTMLElement>;
  children?: ReactNode;
}

export function V2CalculationLayer({
  layer,
  fromFacts = false,
  anchorRef,
  children,
}: V2CalculationLayerProps) {
  const planets = !fromFacts || layer.planetPositions.length > 0;
  const balance = !fromFacts || hasBalanceBars(layer.balanceBars);
  const houses = !fromFacts || layer.houseEmphasis.bars.length > 0;
  const network = !fromFacts || layer.aspectNetwork.edges.length > 0;
  return (
    <section
      ref={anchorRef}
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
        {fromFacts && layer.summaryNote && (
          <p className="mt-3 text-sm leading-6 text-text-secondary">
            {layer.summaryNote}
          </p>
        )}
        <V2KeyIndicators
          indicators={layer.keyIndicators}
          fromFacts={fromFacts}
        />
      </header>
      {(planets || balance) && (
        <div
          className={
            planets && balance
              ? "grid items-start gap-[18px] min-[1200px]:grid-cols-[minmax(0,1fr)_clamp(20rem,28%,28rem)]"
              : undefined
          }
        >
          {planets && (
            <div className="min-w-0">
              <V2PlanetPositionsTable
                positions={layer.planetPositions}
                fromFacts={fromFacts}
              />
            </div>
          )}
          {balance && (
            <div className="min-w-0">
              <V2BalanceBars
                balanceBars={layer.balanceBars}
                fromFacts={fromFacts}
              />
            </div>
          )}
        </div>
      )}
      {(houses || network) && (
        <div
          className={
            houses && network
              ? "grid items-start gap-[18px] min-[1200px]:grid-cols-2"
              : undefined
          }
        >
          {houses && (
            <div className="min-w-0 w-full">
              <V2HouseEmphasis
                houseEmphasis={layer.houseEmphasis}
                fromFacts={fromFacts}
              />
            </div>
          )}
          {network && (
            <div className="min-w-0 w-full">
              <V2AspectNetwork
                network={layer.aspectNetwork}
                fromFacts={fromFacts}
              />
            </div>
          )}
        </div>
      )}
      {(!fromFacts || layer.selectedAspects.length > 0) && (
        <V2KeyAspectsTable
          fromFacts={fromFacts}
          selectedAspects={layer.selectedAspects}
          remainingAspects={layer.remainingAspects}
        />
      )}
      <V2CalculationMatrix
        fromFacts={fromFacts}
        matrix={layer.calculationMatrix}
        aspects={layer.keyAspects}
      />
      {children}
    </section>
  );
}
