import Link from "next/link";
import type { ReactNode } from "react";
import { Card } from "@/components/ui/primitives";
import { InfoTip } from "@/components/ui/tooltip";
import { TT_ASSESSED, TT_COVERAGE, TT_FULL_COVERAGE } from "@/lib/domain/copy";
import { STATUS_META, STATUS_ORDER } from "@/lib/domain/status";
import type { ClaimSummary, StatusCounts, VerificationStatus } from "@/lib/types/domain";
import { cn } from "@/lib/utils/cn";
import { StatusIcon } from "./status";

export function MetricCard({
  label,
  value,
  description,
  tooltip,
  block = "pearl",
}: {
  label: string;
  value: ReactNode;
  description: ReactNode;
  tooltip?: string;
  /** Colour block for editorial colour-blocking. */
  block?: "pearl" | "ocean" | "navy" | "silver";
}) {
  const dark = block === "ocean" || block === "navy";
  return (
    <Card
      className={cn(
        "flex flex-col rounded-sheet px-6 pt-5 pb-6 md:px-7 md:pt-6 md:pb-7",
        block !== "pearl" && `block-${block}`,
        dark && "[&_button]:border-pearl [&_button]:text-pearl",
      )}
    >
      <div className="flex items-center gap-1.5">
        <p className="eyebrow">{label}</p>
        {tooltip && <InfoTip content={tooltip} label={`About ${label}`} />}
      </div>
      <p className="numeral mt-6 text-[56px] md:mt-10 md:text-[76px]">{value}</p>
      <p className={cn("mt-4 border-t-2 pt-3 text-[13px] leading-snug font-medium", dark ? "border-pearl" : "border-navy text-muted")}>{description}</p>
    </Card>
  );
}

/** Total · Assessed · Coverage. All values derive from one ClaimSummary. */
export function SummaryMetrics({ summary, totalDescription }: { summary: ClaimSummary; totalDescription: string }) {
  return (
    <div className="grid gap-5 md:grid-cols-3">
      <MetricCard block="ocean" label="Total Claims" value={summary.total} description={totalDescription} tooltip="Propositions of law identified in the documents." />
      <MetricCard block="silver" label="Assessed" value={summary.assessed} description="Claims that could be assessed" tooltip={TT_ASSESSED} />
      <MetricCard
        block="navy"
        label="Verification Coverage"
        value={`${summary.coverage}%`}
        description={`${summary.assessed} of ${summary.total} claims assessed against available sources`}
        tooltip={summary.coverage === 100 ? `${TT_COVERAGE} ${TT_FULL_COVERAGE}` : TT_COVERAGE}
      />
    </div>
  );
}

export function breakdownAriaLabel(counts: StatusCounts, total: number) {
  return `Status breakdown: ${counts.supported} supported, ${counts.partially_supported} partially supported, ${counts.unsupported} unsupported, ${counts.unable_to_verify} unable to verify, of ${total} claims.`;
}

/** Stacked bar, labelled directly. */
export function StatusBreakdownBar({
  counts,
  showLegend = true,
  thin = false,
  className,
}: {
  counts: StatusCounts;
  showLegend?: boolean;
  thin?: boolean;
  className?: string;
}) {
  const total = STATUS_ORDER.reduce((n, s) => n + counts[s], 0);
  return (
    <div className={className}>
      <div
        role="img"
        aria-label={breakdownAriaLabel(counts, total)}
        className={cn("flex w-full overflow-hidden rounded-[3px] border-2 border-navy bg-pearl [&>*+*]:border-l-2 [&>*+*]:border-navy", thin ? "h-3" : "h-8")}
      >
        {STATUS_ORDER.filter((s) => counts[s] > 0).map((s) => (
          <span
            key={s}
            className={cn(STATUS_META[s].fill, "h-full min-w-1 origin-left motion-safe:animate-[grow_500ms_steps(8)]")}
            style={{ width: `${(counts[s] / total) * 100}%` }}
          />
        ))}
      </div>
      {showLegend && (
        <ul className="mt-4 flex flex-wrap gap-x-6 gap-y-2 text-[13px]" aria-hidden>
          {STATUS_ORDER.map((s) => (
            <li key={s} className="flex items-center gap-2 text-muted">
              <span className={cn("h-3.5 w-6 rounded-[2px] border-2 border-navy", STATUS_META[s].fill)} />
              <StatusIcon status={s} className="size-3.5" />
              <span className="text-ink">{STATUS_META[s].label}</span>
              <span className="font-semibold text-ink tabular-nums">{counts[s]}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Four status cards; each links to a filtered view. */
export function StatusTiles({
  summary,
  hrefFor,
  active,
  ctaLabel,
  variant = "report",
}: {
  summary: ClaimSummary;
  hrefFor: (status: VerificationStatus) => string;
  active?: VerificationStatus | null;
  ctaLabel?: string;
  variant?: "report" | "dashboard";
}) {
  return (
    <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      {STATUS_ORDER.map((s) => {
        const meta = STATUS_META[s];
        const isActive = active === s;
        return (
          <li key={s}>
            <Link
              href={hrefFor(s)}
              scroll={false}
              aria-current={isActive ? "true" : undefined}
              className={cn(
                "glass glass-interactive group flex h-full flex-col rounded-card px-5 pt-5 pb-5",
                isActive && "bg-silver",
              )}
            >
              <span className="flex items-center gap-2.5">
                <span className="flex size-8 items-center justify-center rounded-[3px] border-2 border-navy bg-silver">
                  <StatusIcon status={s} />
                </span>
                <span className="font-display text-[15px] font-bold tracking-[-0.01em] text-ink">{meta.label}</span>
                {isActive && <span className="ml-auto rounded-[3px] border-2 border-navy bg-navy px-1.5 font-mono text-[10px] font-semibold tracking-[0.06em] text-pearl uppercase">Filtered</span>}
              </span>
              <span className="mt-5 flex items-baseline gap-2">
                <span className="numeral text-[52px] text-ink">{summary.counts[s]}</span>
                <span className="text-[13px] text-muted tabular-nums">
                  {summary.percentages[s]}%{variant === "report" ? " of claims" : ""}
                </span>
              </span>
              {variant === "dashboard" && <span className="mt-2 text-[13px] leading-snug text-muted">{meta.short}</span>}
              {ctaLabel && (
                <span className="mt-auto inline-flex items-center gap-1 pt-5 font-mono text-[11px] font-semibold tracking-[0.08em] text-ink uppercase underline decoration-2 underline-offset-4 group-hover:text-primary">
                  {ctaLabel}
                  <span aria-hidden className="transition-transform duration-200 group-hover:translate-x-0.5">→</span>
                </span>
              )}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}
