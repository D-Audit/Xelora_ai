'use client';

import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import type { FloatingSize } from '@/lib/is-desktop';

/**
 * Floating mode: Xelora Desktop as a small always-on-top window beside Excel.
 * Older desktop builds only support on/off; `supportsSizes` says whether the
 * Small / Medium / Large choice is available.
 */
const noSubscription = () => () => {};

export function useFloatingMode() {
  const [enabled, setEnabled] = useState(false);
  const [size, setSize] = useState<FloatingSize>('medium');
  const available = useSyncExternalStore(noSubscription, () => Boolean(window.xeloraDesktop?.setFloatingMode), () => false);
  const supportsSizes = useSyncExternalStore(
    noSubscription,
    () => Boolean(window.xeloraDesktop?.setFloatingSize && window.xeloraDesktop?.getFloatingState),
    () => false,
  );

  useEffect(() => {
    const desktop = window.xeloraDesktop;
    if (!desktop?.setFloatingMode) return;
    if (desktop.getFloatingState) {
      void desktop.getFloatingState().then((state) => { setEnabled(state.enabled); setSize(state.size); });
    } else {
      void desktop.getFloatingMode().then(setEnabled);
    }
    const offState = desktop.onFloatingStateChange?.((state) => { setEnabled(state.enabled); setSize(state.size); });
    const offMode = desktop.onFloatingModeChange((value) => setEnabled(value));
    return () => { offState?.(); offMode?.(); };
  }, []);

  const toggle = useCallback(() => {
    void window.xeloraDesktop?.setFloatingMode(!enabled);
  }, [enabled]);

  const choose = useCallback((next: FloatingSize) => {
    setSize(next);
    void window.xeloraDesktop?.setFloatingSize?.(next);
  }, []);

  return { available, enabled, size, supportsSizes, toggle, choose };
}
