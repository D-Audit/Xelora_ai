import Link from 'next/link';
import { cn } from '@/lib/utils';

const items = [
  { href: '/admin', label: 'Overview' },
  { href: '/admin/users', label: 'Users' },
  { href: '/admin/subscriptions', label: 'Subscriptions' },
];

export function AdminSidebar({ pathname }: { pathname: string }) {
  return (
    <aside className="flex h-full w-64 flex-col border-r border-xelora-border bg-xelora-sidebar text-xelora-text">
      <div className="px-5 py-4">
        <p className="text-sm font-semibold">Xelora Admin</p>
      </div>
      <nav className="flex-1 px-3 py-3">
        <ul className="space-y-1">
          {items.map((item) => {
            const active = pathname === item.href;
            return (
              <li key={item.href}>
                <Link
                  href={item.href}
                  className={cn(
                    'block rounded-md px-3 py-2 text-sm transition-colors',
                    active ? 'bg-xelora-surface-2' : 'hover:bg-xelora-surface-2'
                  )}
                >
                  {item.label}
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>
    </aside>
  );
}
