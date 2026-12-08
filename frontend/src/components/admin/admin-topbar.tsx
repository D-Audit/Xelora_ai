'use client';

import { useRouter } from 'next/navigation';
import { LogOut } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useAuthStore } from '@/stores/auth-store';

export function AdminTopbar() {
  const router = useRouter();
  const logout = useAuthStore((state) => state.logout);

  return (
    <header className="sticky top-0 z-20 flex h-14 items-center justify-between border-b border-xelora-border bg-white px-4 sm:px-6">
      <div className="ml-auto">
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            logout();
            router.push('/login');
          }}
        >
          <LogOut className="h-4 w-4" />
          Sign out
        </Button>
      </div>
    </header>
  );
}
