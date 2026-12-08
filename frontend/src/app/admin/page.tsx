'use client';

import { useEffect, useState } from 'react';
import { DashboardPageHeader } from '@/components/dashboard/page-header';
import { Card } from '@/components/ui/card';
import { StatePanel } from '@/components/site/state-panel';

/** The response of GET /admin/stats (backend/admin.py). */
interface Stats {
  totalUsers: number;
  activeSubscriptions: number;
  trialingSubscriptions: number;
  totalTasks: number;
  totalWorkflows: number;
  totalWorkflowRuns: number;
  subscriptionsByTier: Record<string, number>;
}

export default function AdminPage() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch('/api/admin/stats', { cache: 'no-store' })
      .then(async (res) => {
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Could not load stats.');
        setStats(data);
      })
      .catch((err) => setError(err instanceof Error ? err.message : 'Could not load stats.'));
  }, []);

  const header = <DashboardPageHeader title="Overview" description="Accounts, subscriptions and activity." />;

  if (!stats) {
    return (
      <div className="space-y-6">
        {header}
        {error
          ? <StatePanel kind="empty" title="Could not load stats" description={error} />
          : <StatePanel kind="loading" title="Loading" description="Fetching the latest figures." />}
      </div>
    );
  }

  const cards: [string, number][] = [
    ['Users', stats.totalUsers],
    ['Active subscriptions', stats.activeSubscriptions],
    ['On trial', stats.trialingSubscriptions],
    ['Tasks', stats.totalTasks],
    ['Workflows', stats.totalWorkflows],
    ['Workflow runs', stats.totalWorkflowRuns],
  ];

  return (
    <div className="space-y-6">
      {header}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {cards.map(([label, value]) => (
          <Card key={label} className="p-5">
            <p className="text-sm text-xelora-text-secondary">{label}</p>
            <p className="mt-2 text-2xl font-semibold tabular-nums text-xelora-text">{value.toLocaleString()}</p>
          </Card>
        ))}
      </div>
      <Card className="p-5">
        <h2 className="text-base font-semibold text-xelora-text">Subscriptions by plan</h2>
        <dl className="mt-3 divide-y divide-xelora-border">
          {Object.entries(stats.subscriptionsByTier).map(([tier, count]) => (
            <div key={tier} className="flex justify-between py-2 text-sm">
              <dt className="capitalize text-xelora-text-secondary">{tier}</dt>
              <dd className="tabular-nums text-xelora-text">{count.toLocaleString()}</dd>
            </div>
          ))}
        </dl>
      </Card>
    </div>
  );
}
