'use client';

import { useState, useSyncExternalStore } from 'react';
import Link from 'next/link';
import { Button } from '@/components/ui/button';

const KEY = 'xelora:site-notice-seen';
const noSubscription = () => () => {};
const alreadySeen = () => {
  try { return window.localStorage.getItem(KEY) === '1'; } catch { return false; }
};

/**
 * A first-visit notice on the public website. Xelora sets only essential
 * cookies (see /cookies), so it informs rather than asks for consent. Adding
 * analytics or advertising later would need a real accept/reject choice.
 */
export function SiteNotice() {
  const seen = useSyncExternalStore(noSubscription, alreadySeen, () => true);
  const [dismissed, setDismissed] = useState(false);
  if (seen || dismissed) return null;

  const dismiss = () => {
    try { window.localStorage.setItem(KEY, '1'); } catch { /* storage unavailable */ }
    setDismissed(true);
  };

  return (
    <div role="region" aria-label="Cookies and terms" className="web-only xl-enter fixed inset-x-4 bottom-4 z-40 mx-auto flex max-w-2xl flex-col gap-3 rounded-xl border border-xelora-border-strong bg-xelora-surface p-4 shadow-lg sm:flex-row sm:items-center">
      <p className="flex-1 text-sm leading-6 text-xelora-text-secondary">
        We use only the cookies needed to run Xelora. By using it you agree to our{' '}
        <Link href="/terms" className="text-xelora-text underline underline-offset-2">Terms</Link> and{' '}
        <Link href="/privacy" className="text-xelora-text underline underline-offset-2">Privacy Policy</Link>.{' '}
        <Link href="/cookies" className="text-xelora-text underline underline-offset-2">About cookies</Link>
      </p>
      <Button variant="dark" size="sm" className="self-end sm:self-auto" onClick={dismiss}>Got it</Button>
    </div>
  );
}
