'use client';

import { useState } from 'react';
import { Check, Copy, FileSpreadsheet, Pencil } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';

const actionButton = 'flex h-7 w-7 items-center justify-center rounded-md text-xelora-text-muted transition-colors hover:bg-xelora-surface-2 hover:text-xelora-text';

export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error('Could not copy.');
    }
  };
  return (
    <button type="button" onClick={() => void copy()} className={actionButton} aria-label={copied ? 'Copied' : label} title={copied ? 'Copied' : label}>
      {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
    </button>
  );
}

/**
 * The user's own message, with Copy and Edit shown on hover or keyboard focus.
 * An edited message is sent as a new one: what Xelora already did in Excel
 * stays, so the earlier exchange is not rewritten.
 */
export function UserMessage({ text, attachment, busy, onResend }: {
  text: string;
  attachment?: string;
  busy: boolean;
  onResend: (text: string) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);

  if (draft !== null) {
    const send = () => {
      if (!draft.trim() || busy) return;
      onResend(draft.trim());
      setDraft(null);
    };
    return (
      <div className="rounded-2xl border border-xelora-border-strong bg-xelora-surface-2 p-3">
        <textarea
          autoFocus
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onFocus={(event) => event.target.setSelectionRange(event.target.value.length, event.target.value.length)}
          onKeyDown={(event) => {
            if (event.key === 'Escape') setDraft(null);
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault();
              send();
            }
          }}
          rows={Math.min(8, Math.max(2, draft.split('\n').length))}
          aria-label="Edit message"
          className="block w-full resize-none bg-transparent px-1 text-[15px] leading-7 text-xelora-text outline-none"
        />
        <div className="mt-2 flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={() => setDraft(null)}>Cancel</Button>
          <Button variant="dark" size="sm" disabled={busy || !draft.trim()} onClick={send}>Send</Button>
        </div>
      </div>
    );
  }

  return (
    <div className="group flex flex-col items-end gap-1">
      {attachment && (
        <span className="inline-flex items-center gap-1.5 rounded-lg border border-xelora-border px-2.5 py-1 text-xs text-xelora-text-secondary">
          <FileSpreadsheet className="h-3.5 w-3.5 text-xelora-green" /> {attachment}
        </span>
      )}
      <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl bg-xelora-surface-2 px-4 py-2.5 text-[15px] leading-7 text-xelora-text">
        {text}
      </div>
      <div className="flex gap-0.5 opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
        <CopyButton text={text} label="Copy message" />
        <button type="button" onClick={() => setDraft(text)} className={actionButton} aria-label="Edit message" title="Edit">
          <Pencil className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
}
