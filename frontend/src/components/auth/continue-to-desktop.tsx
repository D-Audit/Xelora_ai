'use client';

import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { getSession } from '@/services/auth';
import { desktopSecretParam, handBackToDesktop } from '@/lib/is-desktop';
import { Button } from '@/components/ui/button';

/**
 * Browser side of a desktop sign-in: if this browser is already signed in,
 * offer that account in one click instead of asking for the password again.
 */
export function ContinueToDesktop() {
  const [email, setEmail] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!desktopSecretParam()) return;
    getSession().then((session) => setEmail(session?.user.email ?? null)).catch(() => setEmail(null));
  }, []);

  if (!email) return null;

  const proceed = async () => {
    setPending(true);
    setFailed(false);
    if (!(await handBackToDesktop(false).catch(() => false))) {
      setPending(false);
      setFailed(true);
    }
  };

  return (
    <div className="mb-6 rounded-xl border border-xelora-border p-4 text-center">
      <p className="truncate text-sm text-xelora-text-secondary">You are signed in as <span className="text-xelora-text">{email}</span></p>
      <Button variant="dark" size="lg" className="mt-3 w-full" onClick={() => void proceed()} disabled={pending}>
        {pending && <Loader2 className="h-4 w-4 animate-spin" />}
        Continue to Xelora Desktop
      </Button>
      {failed && <p className="mt-2 text-xs text-xelora-error" role="alert">That did not work. Sign in again below.</p>}
    </div>
  );
}
