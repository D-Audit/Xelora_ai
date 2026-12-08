'use client';

import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { XeloraMark } from '@/components/ui/xelora-loader';
import { useAuthStore } from '@/stores/auth-store';
import { site } from '@/lib/site';

/**
 * Asks a signed-in user to accept the current Terms and Privacy Policy once,
 * and again when `site.legalUpdated` changes. If the check itself fails, the
 * app stays usable and asks again next time.
 */
export function TermsGate() {
  const logout = useAuthStore((state) => state.logout);
  const [needed, setNeeded] = useState(false);
  const [agreed, setAgreed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    fetch('/api/legal/acceptance', { cache: 'no-store' })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: { versions?: string[] } | null) => {
        if (data?.versions && !data.versions.includes(site.legalUpdated)) setNeeded(true);
      })
      .catch(() => undefined);
  }, []);

  if (!needed) return null;

  const accept = async () => {
    setSaving(true);
    setFailed(false);
    const res = await fetch('/api/legal/acceptance', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ version: site.legalUpdated }),
    }).catch(() => null);
    setSaving(false);
    if (res?.ok) setNeeded(false);
    else setFailed(true);
  };

  const link = (href: string, label: string) => (
    <a href={href} target="_blank" rel="noopener noreferrer" className="text-xelora-text underline underline-offset-2">{label}</a>
  );

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 p-4">
      <div role="dialog" aria-modal="true" aria-labelledby="terms-title" className="xl-enter w-full max-w-md rounded-2xl border border-xelora-border bg-xelora-surface p-6 shadow-lg">
        <XeloraMark size={32} />
        <h2 id="terms-title" className="mt-4 text-lg font-semibold text-xelora-text">Before you continue</h2>
        <ul className="mt-3 list-disc space-y-1.5 pl-5 text-sm leading-6 text-xelora-text-secondary">
          <li>Xelora changes workbooks and files only to carry out what you ask.</li>
          <li>To do that, your request and the content it needs are sent to our AI provider.</li>
          <li>AI can make mistakes. Check important results and keep a copy of important files.</li>
        </ul>
        <div className="mt-5 flex items-start gap-2.5">
          <Checkbox id="terms-agree" autoFocus checked={agreed} onCheckedChange={(value) => setAgreed(value === true)} className="mt-0.5" />
          <Label htmlFor="terms-agree" className="cursor-pointer text-sm font-normal leading-5 text-xelora-text-secondary">
            I agree to the {link('/terms', 'Terms of Service')}, {link('/acceptable-use', 'Acceptable Use Policy')} and{' '}
            {link('/privacy', 'Privacy Policy')}.
          </Label>
        </div>
        {failed && <p role="alert" className="mt-3 text-sm text-xelora-error">That did not save. Please try again.</p>}
        <div className="mt-6 flex justify-end gap-2">
          <Button variant="ghost" onClick={() => void logout().then(() => window.location.assign('/login'))}>Sign out</Button>
          <Button variant="dark" disabled={!agreed || saving} onClick={() => void accept()}>
            {saving && <Loader2 className="h-4 w-4 animate-spin" />}
            Agree and continue
          </Button>
        </div>
      </div>
    </div>
  );
}
