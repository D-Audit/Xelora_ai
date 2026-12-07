import { useSyncExternalStore } from 'react';

/**
 * Detects whether the app is running inside the Xelora Desktop
 * Electron wrapper (desktop/), as opposed to a
 * regular browser tab.
 *
 * Relies on window.xeloraDesktop.isDesktopApp, which
 * desktop/preload.js exposes via contextBridge - see that
 * file. This is a UX signal only (which nav items/pages to show), not
 * a security boundary - nothing sensitive is gated by it, since
 * anyone could technically fake this in devtools, but there's nothing
 * to protect here: the underlying /task endpoint is still protected
 * by real auth and plan limits either way.
 */
export interface LocalAgentStatus {
  state: 'stopped' | 'starting' | 'running' | 'error' | 'unpaired' | 'unavailable';
  message: string;
  paired: boolean;
  userId: string | null;
  tokenId: number | null;
  apiUrl: string | null;
}

export type FloatingSize = 'small' | 'medium' | 'large';

export interface FloatingState {
  enabled: boolean;
  size: FloatingSize;
  sizes: FloatingSize[];
}

declare global {
  interface Window {
    xelora?: {
      getAppInfo?: () => Promise<unknown>;
    };
    xeloraDesktop?: {
      platform: string;
      version: string;
      isDesktopApp: boolean;
      reload: () => void;
      setFloatingMode: (enabled: boolean) => Promise<boolean>;
      getFloatingMode: () => Promise<boolean>;
      onFloatingModeChange: (callback: (enabled: boolean) => void) => () => void;
      /** Floating sizes; present in Xelora Desktop builds that support them. */
      setFloatingSize?: (size: FloatingSize) => Promise<boolean>;
      getFloatingState?: () => Promise<FloatingState>;
      onFloatingStateChange?: (callback: (state: FloatingState) => void) => () => void;
      /** Opens sign-in or sign-up in the system browser (desktop/main.js). */
      signInWithBrowser?: (provider: 'google' | 'microsoft' | 'email' | 'signup') => Promise<boolean>;
      /** Matches the window's title bar to the app theme (desktop/main.js). */
      setTheme?: (theme: 'light' | 'dark') => Promise<void>;
      /** Local agent that runs this user's tasks in Excel (desktop/agent.js). */
      agent?: {
        getStatus: () => Promise<LocalAgentStatus>;
        start: () => Promise<LocalAgentStatus>;
        pair: (details: { apiUrl: string; token: string; tokenId: number; userId: string }) => Promise<LocalAgentStatus>;
        unpair: () => Promise<LocalAgentStatus>;
        onChange: (callback: (status: LocalAgentStatus) => void) => () => void;
      };
    };
  }
}

/** The secret Xelora Desktop put on the sign-in link it opened in the browser, if any. */
export function desktopSecretParam(): string | null {
  if (typeof window === 'undefined') return null;
  const value = new URLSearchParams(window.location.search).get('desktop');
  return value && /^[A-Za-z0-9_-]{32,128}$/.test(value) ? value : null;
}

/** Returns the signed-in browser session to Xelora Desktop. True if it was handed back. */
export async function handBackToDesktop(isNewUser: boolean): Promise<boolean> {
  const secret = desktopSecretParam();
  if (!secret) return false;
  const res = await fetch('/api/auth/desktop/seal', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ secret, isNewUser }),
  });
  if (!res.ok) return false;
  const { code } = (await res.json()) as { code: string };
  window.location.href = `/desktop-signin?code=${encodeURIComponent(code)}`;
  return true;
}

export function isDesktopApp(): boolean {
  if (typeof window === 'undefined') return false;
  return Boolean(window.xeloraDesktop?.isDesktopApp || window.xelora);
}

/**
 * Xelora is a desktop app: in a regular browser the workspace pages ask the
 * user to open Xelora Desktop instead. Set NEXT_PUBLIC_ENABLE_WEB_APP=true to
 * use the workspace in a browser (local development and testing).
 */
export const webAppEnabled = process.env.NEXT_PUBLIC_ENABLE_WEB_APP === 'true';

const noSubscription = () => () => {};

/** React hook form of isDesktopApp(): false during server rendering, then the real value. */
export function useIsDesktop(): boolean {
  return useSyncExternalStore(noSubscription, isDesktopApp, () => false);
}
