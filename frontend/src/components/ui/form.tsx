import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/lib/utils/cn";

const CONTROL_BASE =
  "rounded-control border-2 border-navy bg-pearl px-3.5 text-sm font-medium text-ink transition-[box-shadow,translate] duration-100 placeholder:font-normal placeholder:text-subtle hover:bg-silver focus:bg-pearl focus:shadow-brutal-sm focus:outline-none focus:-translate-x-px focus:-translate-y-px aria-invalid:border-dashed";
const CONTROL = `w-full ${CONTROL_BASE}`;

export function Field({
  id,
  label,
  helper,
  error,
  optional,
  children,
}: {
  id: string;
  label: string;
  helper?: ReactNode;
  error?: string | null;
  optional?: boolean;
  children: ReactNode;
}) {
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-ink">
        {label}
        {optional && <span className="ml-1 font-normal text-muted">(optional)</span>}
      </label>
      {children}
      {error ? (
        <p id={`${id}-error`} role="alert" className="mt-1.5 text-[13px] text-unsupported">
          {error}
        </p>
      ) : (
        helper && (
          <p id={`${id}-helper`} className="mt-1.5 text-[13px] text-muted">
            {helper}
          </p>
        )
      )}
    </div>
  );
}

export function TextInput({ className, ...props }: ComponentProps<"input">) {
  return <input className={cn(CONTROL, "h-10", className)} {...props} />;
}

export function TextArea({ className, ...props }: ComponentProps<"textarea">) {
  return <textarea className={cn(CONTROL, "min-h-48 py-2.5 leading-relaxed", className)} {...props} />;
}

export function Select({ className, ...props }: ComponentProps<"select">) {
  // Callers that pass a width (e.g. w-auto in toolbars) opt out of the full-width default; cn() does not merge classes.
  return <select className={cn(CONTROL_BASE, /(^|\s)(max-)?w-/.test(className ?? "") ? undefined : "w-full", "h-10 pr-8", className)} {...props} />;
}

/** Accessible switch built on a checkbox. */
export function Toggle({
  id,
  label,
  helper,
  checked,
  onChange,
  disabled,
}: {
  id: string;
  label: string;
  helper?: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div>
        <label htmlFor={id} className="text-sm font-medium text-ink">
          {label}
        </label>
        {helper && (
          <p id={`${id}-helper`} className="mt-0.5 text-[13px] text-muted">
            {helper}
          </p>
        )}
      </div>
      <span className="relative inline-flex shrink-0">
        <input
          id={id}
          type="checkbox"
          role="switch"
          checked={checked}
          disabled={disabled}
          aria-describedby={helper ? `${id}-helper` : undefined}
          onChange={(e) => onChange(e.target.checked)}
          className="peer h-6 w-11 cursor-pointer appearance-none rounded-control border-2 border-navy bg-pearl transition-colors checked:bg-ocean-deep disabled:cursor-not-allowed disabled:border-dashed"
        />
        <span
          aria-hidden
          className="pointer-events-none absolute top-1 left-1 size-4 rounded-[2px] bg-navy transition-transform peer-checked:translate-x-5 peer-checked:bg-pearl"
        />
      </span>
    </div>
  );
}

export function Checkbox({ label, className, ...props }: ComponentProps<"input"> & { label: ReactNode }) {
  return (
    <label className={cn("flex items-start gap-2.5 text-sm text-ink", props.disabled && "text-muted", className)}>
      <input type="checkbox" className="mt-0.5 size-4 rounded-[2px] border-2 border-navy accent-[var(--color-ocean-deep)]" {...props} />
      <span>{label}</span>
    </label>
  );
}
