import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/lib/utils/cn";

export function Card({ className, tone = "plain", ...props }: ComponentProps<"div"> & { tone?: "plain" | "tint" }) {
  return <div className={cn(tone === "tint" ? "glass-highlight" : "glass", "rounded-card", className)} {...props} />;
}

export function SectionHeader({
  title,
  subtitle,
  action,
  as: Heading = "h2",
  id,
}: {
  title: string;
  subtitle?: ReactNode;
  action?: ReactNode;
  as?: "h2" | "h3";
  id?: string;
}) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <Heading id={id} className={cn("text-ink", Heading === "h2" ? "font-display text-[22px] font-extrabold tracking-[-0.03em]" : "font-display text-[17px] font-bold tracking-[-0.02em]")}>
          {title}
        </Heading>
        {subtitle && <p className="mt-1 text-sm text-ink">{subtitle}</p>}
      </div>
      {action}
    </div>
  );
}

type Tone = "neutral" | "primary" | "accent" | "supported" | "partial" | "unsupported" | "unverified" | "dark";

const TONE: Record<Tone, string> = {
  neutral: "bg-pearl text-ink border-navy",
  primary: "bg-ocean-tint text-ink border-navy",
  accent: "bg-silver text-ink border-navy",
  supported: "bg-supported-bg text-supported border-navy",
  partial: "bg-partial-bg status-hatch text-partial border-navy",
  unsupported: "bg-unsupported-bg text-unsupported border-double border-[4px]! border-navy",
  unverified: "bg-pearl text-unverified border-dashed border-navy",
  dark: "bg-navy text-pearl border-navy",
};

export function Badge({ tone = "neutral", className, ...props }: ComponentProps<"span"> & { tone?: Tone }) {
  return (
    <span
      className={cn("inline-flex items-center gap-1 rounded-[3px] border-2 px-1.5 py-px font-mono text-[10.5px] font-semibold tracking-[0.06em] uppercase whitespace-nowrap", TONE[tone], className)}
      {...props}
    />
  );
}

export function DemoBadge({ className }: { className?: string }) {
  return (
    <Badge tone="accent" className={className}>
      Demo Data
    </Badge>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("animate-pulse rounded-md bg-raised", className)} />;
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="rounded-[3px] border-2 border-b-4 border-navy bg-silver px-1.5 font-mono text-[11px] font-semibold text-ink">{children}</kbd>;
}

export function VisuallyHidden({ children }: { children: ReactNode }) {
  return <span className="sr-only">{children}</span>;
}

/** Monospace citation text. */
export function CitationText({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={cn("font-mono text-[12.5px] text-ink", className)}>{children}</span>;
}
