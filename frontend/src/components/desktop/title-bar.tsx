'use client';

import { useRouter } from 'next/navigation';
import { ArrowLeft, ArrowRight, Maximize2, Menu, PanelLeftClose, PanelLeftOpen, PictureInPicture2 } from 'lucide-react';
import { XeloraLogo } from '@/components/ui/xelora-logo';
import { useUIStore } from '@/stores/ui-store';
import { cn } from '@/lib/utils';
import type { FloatingSize } from '@/lib/is-desktop';
import { useFloatingMode } from './use-floating-mode';
import { FloatCoachmark } from './float-prompts';

const SIZE_LABELS: Record<FloatingSize, { short: string; name: string }> = {
  small: { short: 'S', name: 'Small' },
  medium: { short: 'M', name: 'Medium' },
  large: { short: 'L', name: 'Large' },
};

const noDrag = '[-webkit-app-region:no-drag]';

/**
 * The desktop window's title bar. It is the same colour as the window
 * controls Windows draws on the right (desktop/main.js titleBarOverlay), keeps
 * clear of them, is the drag handle for the window, and holds the floating
 * mode controls so people can find them on every page.
 */
export function DesktopTitleBar() {
  const { sidebarCollapsed, toggleSidebarCollapsed, toggleSidebar } = useUIStore();
  const floating = useFloatingMode();
  const router = useRouter();
  const mac = typeof window !== 'undefined' && window.xeloraDesktop?.platform === 'darwin';
  // Newer builds add a shortcut that also works while Excel has the keyboard.
  const shortcut = (typeof window !== 'undefined' && window.xeloraDesktop?.globalShortcut) || (mac ? '⌘⇧F' : 'Ctrl+Shift+F');
  const navButton = cn(noDrag, 'flex h-7 w-7 items-center justify-center rounded-md text-xelora-text-muted transition-colors hover:bg-xelora-surface-2 hover:text-xelora-text');

  return (
    <div
      className={cn(
        'flex h-9 shrink-0 select-none items-center gap-1 border-b border-xelora-border bg-xelora-bg-main [-webkit-app-region:drag]',
        // Clear the macOS traffic lights on the left / the Windows controls on the right.
        mac ? 'pl-[78px] pr-2' : 'pl-2 pr-[146px]',
      )}
    >
      <button
        type="button"
        onClick={toggleSidebar}
        className={cn(noDrag, 'flex h-7 w-7 items-center justify-center rounded-md text-xelora-text-muted transition-colors hover:bg-xelora-surface-2 hover:text-xelora-text', floating.enabled ? 'flex' : 'lg:hidden')}
        aria-label="Open navigation"
      >
        <Menu className="h-4 w-4" />
      </button>
      {!floating.enabled && (
        <button
          type="button"
          onClick={toggleSidebarCollapsed}
          className={cn(noDrag, 'hidden h-7 w-7 items-center justify-center rounded-md text-xelora-text-muted transition-colors hover:bg-xelora-surface-2 hover:text-xelora-text lg:flex')}
          aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        >
          {sidebarCollapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
        </button>
      )}
      {!floating.enabled && (
        <>
          <button type="button" onClick={() => router.back()} className={navButton} aria-label="Back" title="Back">
            <ArrowLeft className="h-4 w-4" />
          </button>
          <button type="button" onClick={() => router.forward()} className={navButton} aria-label="Forward" title="Forward">
            <ArrowRight className="h-4 w-4" />
          </button>
        </>
      )}
      <div className="ml-2 flex items-center gap-2 [&_svg]:h-[18px] [&_svg]:w-[18px]">
        <XeloraLogo size="sm" showWordmark={false} />
        {!floating.enabled && <span className="text-[13px] font-semibold tracking-tight text-xelora-text">Xelora</span>}
      </div>

      {floating.available && (
        <div className={cn(noDrag, 'relative ml-auto flex items-center gap-1.5')}>
          {floating.enabled && floating.supportsSizes && (
            <div className="flex h-7 items-center rounded-md border border-xelora-border bg-xelora-surface p-0.5" role="radiogroup" aria-label="Floating window size">
              {(Object.keys(SIZE_LABELS) as FloatingSize[]).map((size) => (
                <button
                  key={size}
                  type="button"
                  role="radio"
                  aria-checked={floating.size === size}
                  onClick={() => floating.choose(size)}
                  title={`${SIZE_LABELS[size].name} window`}
                  className={cn(
                    'h-[22px] w-7 rounded text-[11px] font-semibold transition-colors',
                    floating.size === size ? 'bg-xelora-text text-xelora-surface' : 'text-xelora-text-muted hover:text-xelora-text',
                  )}
                >
                  {SIZE_LABELS[size].short}
                </button>
              ))}
            </div>
          )}
          <button
            type="button"
            onClick={floating.toggle}
            title={floating.enabled ? `Back to the full window (${shortcut})` : `Keep Xelora in a small window on top of Excel (${shortcut})`}
            className={cn(
              'flex h-7 items-center gap-1.5 rounded-md text-xs font-medium transition-colors',
              floating.enabled ? 'w-7 justify-center' : 'px-2.5',
              floating.enabled
                ? 'text-xelora-text-secondary hover:bg-xelora-surface-2 hover:text-xelora-text'
                : 'border border-xelora-border bg-xelora-surface text-xelora-text hover:border-xelora-border-strong hover:bg-xelora-surface-2',
            )}
          >
            {floating.enabled ? <Maximize2 className="h-3.5 w-3.5" /> : <PictureInPicture2 className="h-3.5 w-3.5" />}
            {floating.enabled ? <span className="sr-only">Full window</span> : 'Float over Excel'}
          </button>
          {!floating.enabled && <FloatCoachmark shortcut={shortcut} onTry={floating.toggle} />}
        </div>
      )}
    </div>
  );
}
