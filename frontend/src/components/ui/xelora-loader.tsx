import { cn } from '@/lib/utils';

/**
 * Xelora's mark. When `animate` is set, the four tiles light up in turn,
 * clockwise. The desktop splash (desktop/assets/splash.html) draws the same.
 */
export function XeloraMark({ size = 48, animate = false }: { size?: number; animate?: boolean }) {
  const tile = animate ? 'xl-tile' : undefined;
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true" className="shrink-0">
      <g className={tile}>
        <rect x="1" y="1" width="14" height="14" rx="3" fill="#0B5D46" />
        <path d="M5 5l6 6M11 5l-6 6" stroke="#00ED64" strokeWidth="2.2" strokeLinecap="round" />
      </g>
      <g className={tile} style={{ animationDelay: '0.2s' }}>
        <rect x="17" y="1" width="14" height="14" rx="3" fill="#00845E" />
      </g>
      <g className={tile} style={{ animationDelay: '0.4s' }}>
        <rect x="17" y="17" width="14" height="14" rx="3" fill="#0B5D46" />
        <path d="M21 21l6 6M27 21l-6 6" stroke="#00ED64" strokeWidth="2.2" strokeLinecap="round" />
      </g>
      <g className={tile} style={{ animationDelay: '0.6s' }}>
        <rect x="1" y="17" width="14" height="14" rx="3" fill="#00845E" />
      </g>
    </svg>
  );
}

/** Loading state: `full` centres the mark in the window; otherwise it fits a panel. */
export function XeloraLoader({ full = false, size = 48, label = 'Loading', className }: {
  full?: boolean;
  size?: number;
  label?: string;
  className?: string;
}) {
  return (
    <div role="status" aria-label={label} className={cn('flex items-center justify-center', full ? 'min-h-screen bg-xelora-bg-main' : 'py-16', className)}>
      <XeloraMark size={size} animate />
    </div>
  );
}
