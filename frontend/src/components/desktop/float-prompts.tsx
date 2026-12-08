'use client';

import { useEffect, useState, useSyncExternalStore } from 'react';
import { PictureInPicture2 } from 'lucide-react';
import { Button } from '@/components/ui/button';

const COACH_KEY = 'xelora:float-coach-seen';
const AUTO_KEY = 'xelora:auto-float';
const AUTO_EVENT = 'xelora:auto-float-changed';

function read(key: string): string | null {
  try { return window.localStorage.getItem(key); } catch { return null; }
}
function write(key: string, value: string) {
  try { window.localStorage.setItem(key, value); } catch { /* storage unavailable */ }
}

function subscribe(onChange: () => void) {
  window.addEventListener(AUTO_EVENT, onChange);
  return () => window.removeEventListener(AUTO_EVENT, onChange);
}

/** Whether Xelora floats by itself when a task starts in Excel. */
export function useAutoFloat(): [boolean, (value: boolean) => void] {
  const enabled = useSyncExternalStore(subscribe, () => read(AUTO_KEY) === '1', () => false);
  const set = (value: boolean) => {
    write(AUTO_KEY, value ? '1' : '0');
    window.dispatchEvent(new Event(AUTO_EVENT));
  };
  return [enabled, set];
}

/** Shown once, under the title bar's Float button. */
export function FloatCoachmark({ shortcut, onTry }: { shortcut: string; onTry: () => void }) {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (read(COACH_KEY)) return;
    const timer = window.setTimeout(() => setOpen(true), 1200);
    return () => window.clearTimeout(timer);
  }, []);

  if (!open) return null;

  const dismiss = () => {
    write(COACH_KEY, '1');
    setOpen(false);
  };

  return (
    <div
      role="dialog"
      aria-labelledby="float-coach-title"
      onKeyDown={(event) => { if (event.key === 'Escape') dismiss(); }}
      className="xl-enter absolute right-0 top-full z-50 mt-2.5 w-72 rounded-xl border border-xelora-border-strong bg-xelora-surface p-4 text-left shadow-lg"
    >
      <span aria-hidden="true" className="absolute -top-[5px] right-12 h-2.5 w-2.5 rotate-45 border-l border-t border-xelora-border-strong bg-xelora-surface" />
      <p id="float-coach-title" className="text-sm font-semibold text-xelora-text">Keep Xelora beside Excel</p>
      <p className="mt-1.5 text-[13px] font-normal leading-5 text-xelora-text-secondary">
        Float it in a small window on top of Excel and watch changes as they happen. Shortcut: {shortcut}.
      </p>
      <div className="mt-3 flex justify-end gap-2">
        <Button variant="ghost" size="sm" onClick={dismiss}>Got it</Button>
        <Button variant="dark" size="sm" onClick={() => { dismiss(); onTry(); }}>Try it</Button>
      </div>
    </div>
  );
}

/** Offered in the chat while Excel work is running in the full window. */
export function FloatOffer({ onFloat, onAlways }: { onFloat: () => void; onAlways: () => void }) {
  return (
    <div className="xl-enter flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-xelora-border px-3.5 py-2.5">
      <PictureInPicture2 className="h-4 w-4 shrink-0 text-xelora-text-muted" />
      <p className="min-w-0 flex-1 text-sm text-xelora-text-secondary">Watch this happen in Excel.</p>
      <Button variant="ghost" size="sm" onClick={onAlways}>Always float</Button>
      <Button variant="outline" size="sm" onClick={onFloat}>Float window</Button>
    </div>
  );
}
