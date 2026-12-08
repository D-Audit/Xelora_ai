'use client';

import { useState } from 'react';
import Link from 'next/link';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { XeloraLogo } from '@/components/ui/xelora-logo';

/**
 * The sign-in screen inside Xelora Desktop. As in other desktop apps, the app
 * itself asks for no password: it opens the browser, waits, and receives the
 * session back (desktop/main.js). `onUseForm` is the fallback for an installed
 * build too old to open the browser for email sign-in.
 */
export function DesktopAuth({ onUseForm }: { onUseForm: () => void }) {
  const [waiting, setWaiting] = useState<'email' | 'signup' | null>(null);

  const open = async (mode: 'email' | 'signup') => {
    setWaiting(mode);
    try {
      await window.xeloraDesktop?.signInWithBrowser?.(mode);
    } catch {
      onUseForm();
    }
  };

  return (
    <div className="flex flex-col items-center text-center">
      <XeloraLogo size="lg" showWordmark={false} />

      {waiting ? (
        <div aria-live="polite" className="w-full">
          <h1 className="mt-6 text-2xl font-semibold text-xelora-text">Continue in your browser</h1>
          <p className="mt-2 text-sm leading-6 text-xelora-text-secondary">
            Finish {waiting === 'signup' ? 'creating your account' : 'signing in'} there. This window updates when you are done.
          </p>
          <p className="mt-8 flex items-center justify-center gap-2 text-sm text-xelora-text-muted">
            <Loader2 className="h-4 w-4 animate-spin" /> Waiting for your browser
          </p>
          <Button variant="outline" size="lg" className="mt-6 w-full" onClick={() => void open(waiting)}>
            Open the browser again
          </Button>
          <Button variant="ghost" size="lg" className="mt-2 w-full" onClick={() => setWaiting(null)}>
            Cancel
          </Button>
        </div>
      ) : (
        <div className="w-full">
          <h1 className="mt-6 text-2xl font-semibold text-xelora-text">Welcome to Xelora</h1>
          <p className="mt-2 text-sm text-xelora-text-secondary">Sign in to start working in Excel.</p>
          <Button variant="dark" size="lg" className="mt-8 w-full" onClick={() => void open('email')}>
            Sign in
          </Button>
          <Button variant="outline" size="lg" className="mt-2.5 w-full" onClick={() => void open('signup')}>
            Create account
          </Button>
          <p className="mt-6 text-xs leading-5 text-xelora-text-muted">
            Opens your browser. By continuing you agree to the{' '}
            <Link href="/terms" className="underline hover:text-xelora-text">Terms</Link> and{' '}
            <Link href="/privacy" className="underline hover:text-xelora-text">Privacy Policy</Link>.
          </p>
        </div>
      )}
    </div>
  );
}
