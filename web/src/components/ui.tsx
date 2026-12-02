import Link from "next/link";
import type { ReactNode } from "react";
import type { RunStatus } from "@/lib/api";

export function Card({ title, actions, children }: { title?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="overflow-hidden rounded-xl border border-zinc-200 bg-white">
      {(title || actions) && (
        <div className="flex min-h-14 items-center justify-between gap-4 border-b border-zinc-200 px-5 py-3">
          {title && <h2 className="text-[15px] font-semibold text-zinc-900">{title}</h2>}
          {actions}
        </div>
      )}
      <div className="p-5">{children}</div>
    </section>
  );
}

export function Button({
  children, onClick, type = "button", variant = "primary", disabled,
}: {
  children: ReactNode; onClick?: () => void; type?: "button" | "submit";
  variant?: "primary" | "ghost" | "danger"; disabled?: boolean;
}) {
  const styles = {
    primary: "bg-zinc-900 text-white hover:bg-zinc-700",
    ghost: "border border-zinc-300 hover:bg-zinc-100 dark:border-[#34373f] dark:bg-[#22242a] dark:text-zinc-100 dark:hover:bg-[#2a2d35]",
    danger: "border border-red-300 text-red-700 hover:bg-red-50 dark:border-red-900 dark:text-red-400 dark:hover:bg-red-950",
  }[variant];
  return (
    <button type={type} onClick={onClick} disabled={disabled}
      className={`whitespace-nowrap rounded-lg px-3 py-1.5 text-sm font-medium transition disabled:opacity-50 ${styles}`}>
      {children}
    </button>
  );
}

export const inputCls =
  "w-full rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm text-zinc-900 outline-none focus:border-ember-500 focus:ring-2 focus:ring-ember-100 dark:border-[#34373f] dark:bg-[#22242a] dark:text-[#eceef2] dark:focus:ring-ember-500/20 dark:focus:border-ember-500";

export { ErrorNote } from "./ErrorNote";

const STATUS: Record<string, string> = {
  queued: "bg-zinc-100 text-zinc-700 dark:bg-[#26282e] dark:text-[#c9cdd6]",
  provisioning: "bg-amber-100 text-amber-800 dark:bg-[#332914] dark:text-amber-300",
  running: "bg-blue-100 text-blue-800 dark:bg-[#17283d] dark:text-blue-300",
  succeeded: "bg-green-100 text-green-800 dark:bg-[#183324] dark:text-[#5ec27e]",
  ready: "bg-green-100 text-green-800 dark:bg-[#183324] dark:text-[#5ec27e]",
  available: "bg-green-100 text-green-800 dark:bg-[#183324] dark:text-[#5ec27e]",
  failed: "bg-red-100 text-red-800 dark:bg-[#381c1e] dark:text-[#e87c7c]",
  cancelled: "bg-zinc-100 text-zinc-500 line-through dark:bg-[#26282e] dark:text-[#9ca3af] dark:no-underline",
  pending: "bg-amber-100 text-amber-800 dark:bg-[#332914] dark:text-amber-300",
};

export function Badge({ status }: { status: RunStatus | string }) {
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${STATUS[status] ?? STATUS.queued}`}>{status}</span>;
}

/** An empty list. With a title it explains what goes here and offers the next step (an action link or button). */
export function Empty({ children, title, action }: { children?: ReactNode; title?: string; action?: ReactNode }) {
  if (!title && !action) return <p className="py-6 text-center text-sm text-zinc-500">{children}</p>;
  return (
    <div className="flex flex-col items-center px-4 py-8 text-center">
      {title && <div className="text-[15px] font-semibold text-zinc-800 dark:text-zinc-100">{title}</div>}
      {children && <p className="mt-1 max-w-lg text-sm text-zinc-500">{children}</p>}
      {action && <div className="mt-4 flex flex-wrap items-center justify-center gap-3">{action}</div>}
    </div>
  );
}

/** A link styled as the primary button, for "next step" actions. */
export function ActionLink({ href, children, variant = "primary", external }: {
  href: string; children: ReactNode; variant?: "primary" | "ghost"; external?: boolean;
}) {
  const cls = variant === "primary"
    ? "bg-zinc-900 text-white hover:bg-zinc-700 dark:bg-ember-500 dark:hover:bg-ember-500/85"
    : "border border-zinc-300 text-zinc-800 hover:bg-zinc-100 dark:border-[#34373f] dark:text-zinc-100 dark:hover:bg-[#2a2d35]";
  return external
    ? <a href={href} target="_blank" rel="noreferrer" className={`whitespace-nowrap rounded-lg px-3 py-1.5 text-sm font-medium transition ${cls}`}>{children}</a>
    : <Link href={href} className={`whitespace-nowrap rounded-lg px-3 py-1.5 text-sm font-medium transition ${cls}`}>{children}</Link>;
}

export function Crumbs({ items }: { items: { href?: string; label: string }[] }) {
  return (
    <nav className="mb-4 flex gap-2 text-sm text-zinc-500">
      {items.map((it, i) => (
        <span key={i} className="flex gap-2">
          {i > 0 && <span>/</span>}
          {it.href ? <Link href={it.href} className="hover:text-zinc-900 dark:hover:text-zinc-100">{it.label}</Link>
            : <span className="text-zinc-900 dark:text-zinc-100">{it.label}</span>}
        </span>
      ))}
    </nav>
  );
}

export function ago(iso: string | null): string {
  if (!iso) return "—";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return `${Math.max(0, Math.round(s))}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return new Date(iso).toLocaleDateString();
}

export function duration(start: string | null, end: string | null): string {
  if (!start) return "—";
  const s = ((end ? new Date(end) : new Date()).getTime() - new Date(start).getTime()) / 1000;
  const m = Math.floor(s / 60);
  return m >= 60 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${m}m ${Math.round(s % 60)}s`;
}
