import { useEffect, type ReactNode } from 'react';
import { AlertTriangle, Disc3, Info, Loader2, X } from 'lucide-react';

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toLocaleString('pt-BR', { maximumFractionDigits: unit ? 2 : 0 })} ${units[unit]}`;
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('pt-BR');
}

const BADGES: Record<string, string> = {
  DVD: 'bg-blue-600/30 text-blue-200 ring-blue-500/50',
  CD: 'bg-violet-600/30 text-violet-200 ring-violet-500/50',
  ZSO: 'bg-amber-600/30 text-amber-200 ring-amber-500/50',
  ISO: 'bg-slate-600/40 text-slate-200 ring-slate-500/50',
  'Sem capa': 'bg-red-600/30 text-red-200 ring-red-500/50',
  ok: 'bg-emerald-600/30 text-emerald-200 ring-emerald-500/50',
  erro: 'bg-red-600/30 text-red-200 ring-red-500/50',
};

export function Badge({ children, tone }: { children: ReactNode; tone?: string }) {
  const style = BADGES[tone ?? String(children)] ?? BADGES.ISO;
  return <span className={`inline-block rounded px-1.5 py-0.5 text-[11px] font-semibold ring-1 ${style}`}>{children}</span>;
}

export function Spinner({ label }: { label?: string }) {
  return (
    <span className="inline-flex items-center gap-2 text-sm text-slate-400">
      <Loader2 className="size-4 animate-spin" aria-hidden /> {label}
    </span>
  );
}

export function Progress({ value, label }: { value: number; label: string }) {
  const percent = Math.min(100, Math.max(0, Math.round(value)));
  return (
    <div role="progressbar" aria-label={label} aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}
      className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
      <div className="h-full bg-blue-500 transition-all" style={{ width: `${percent}%` }} />
    </div>
  );
}

export function Alert({ tone = 'info', children }: { tone?: 'info' | 'warn' | 'error'; children: ReactNode }) {
  const style = {
    info: 'border-blue-800 bg-blue-950/50 text-blue-100',
    warn: 'border-amber-700 bg-amber-950/50 text-amber-100',
    error: 'border-red-700 bg-red-950/60 text-red-100',
  }[tone];
  const Icon = tone === 'info' ? Info : AlertTriangle;
  return (
    <div role={tone === 'error' ? 'alert' : 'note'} className={`flex gap-3 rounded-lg border p-3 text-sm ${style}`}>
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="min-w-0 break-words">{children}</div>
    </div>
  );
}

export function Modal({ title, onClose, children, wide }: {
  title: string; onClose: () => void; children: ReactNode; wide?: boolean;
}) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-2 sm:p-6" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <div role="dialog" aria-modal="true" aria-label={title}
        className={`flex max-h-full w-full flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl ${wide ? 'max-w-4xl' : 'max-w-md'}`}>
        <div className="flex items-center justify-between gap-3 border-b border-slate-800 px-4 py-3">
          <h2 className="title truncate">{title}</h2>
          <button type="button" className="btn !p-1.5" onClick={onClose} aria-label="Fechar">
            <X className="size-4" />
          </button>
        </div>
        <div className="overflow-y-auto p-4">{children}</div>
      </div>
    </div>
  );
}

export function CoverPlaceholder({ label }: { label: string }) {
  return (
    <div className="flex size-full flex-col items-center justify-center gap-2 bg-gradient-to-b from-blue-950 to-slate-950 p-2 text-center">
      <Disc3 className="size-10 text-blue-500/70" aria-hidden />
      <span className="line-clamp-3 text-xs text-slate-400">{label}</span>
    </div>
  );
}
