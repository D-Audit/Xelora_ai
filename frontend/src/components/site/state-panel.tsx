import { AlertCircle, Lock, Search, ShieldAlert } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { XeloraLoader } from '@/components/ui/xelora-loader';

interface StatePanelProps {
  kind: 'loading' | 'empty' | 'error' | 'permission' | 'plan';
  title: string;
  description: string;
  actionLabel?: string;
  onAction?: () => void;
}

const iconMap = {
  empty: Search,
  error: AlertCircle,
  permission: Lock,
  plan: ShieldAlert,
} as const;

export function StatePanel({
  kind,
  title,
  description,
  actionLabel,
  onAction,
}: StatePanelProps) {
  // Loading needs no card or text: the mark says it, and screen readers get the title.
  if (kind === 'loading') return <XeloraLoader size={40} label={title} />;

  const Icon = iconMap[kind];

  return (
    <Card className="p-6">
      <div className="flex flex-col items-center text-center">
        <Icon className="h-6 w-6 text-xelora-text-muted" strokeWidth={1.5} />
        <h3 className="mt-4 text-base font-semibold text-xelora-text">{title}</h3>
        <p className="mt-2 max-w-md text-sm text-xelora-text-secondary">{description}</p>
        {actionLabel && onAction ? (
          <Button className="mt-5" variant="outline" onClick={onAction}>
            {actionLabel}
          </Button>
        ) : null}
      </div>
    </Card>
  );
}
