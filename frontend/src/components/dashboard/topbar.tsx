'use client';

import { Menu } from 'lucide-react';
import { useUIStore } from '@/stores/ui-store';

/** Narrow browser windows only: opens the sidebar. Xelora Desktop has this in its title bar. */
export function Topbar() {
  const { toggleSidebar } = useUIStore();

  return (
    <header className="flex h-12 shrink-0 items-center px-4 lg:hidden">
      <button
        onClick={toggleSidebar}
        className="flex h-8 w-8 items-center justify-center rounded-lg text-xelora-text-secondary transition-colors hover:bg-xelora-surface-2"
        aria-label="Open navigation"
      >
        <Menu className="h-4 w-4" />
      </button>
    </header>
  );
}
