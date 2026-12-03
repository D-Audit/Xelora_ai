'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { toast } from 'sonner';
import {
  Activity, Bell, ChevronsUpDown, CircleHelp, CreditCard, Download, Files, History, LayoutTemplate, Loader2, LogOut,
  MessageSquare, MonitorSmartphone, MoreHorizontal, PanelLeftClose, PanelLeftOpen, Search, Settings, SquarePen,
  Trash2, Users, Workflow, X,
} from 'lucide-react';
import { cn, getInitials } from '@/lib/utils';
import { useUIStore } from '@/stores/ui-store';
import { useAuthStore } from '@/stores/auth-store';
import { XeloraLogo } from '@/components/ui/xelora-logo';
import { useIsDesktop } from '@/lib/is-desktop';
import { deleteChat, listChats } from '@/services/agent';
import type { ChatSummary } from '@/services/agent';
import { getSubscription, type UsageSummary } from '@/services/billing';
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';

const navItems = [
  { href: '/dashboard/agent', label: 'Chat', icon: MessageSquare },
  { href: '/dashboard/files', label: 'Files', icon: Files },
  { href: '/dashboard/workflows', label: 'Workflows', icon: Workflow },
  { href: '/dashboard/templates', label: 'Templates', icon: LayoutTemplate },
  { href: '/dashboard/history', label: 'Task history', icon: History },
];

/** Groups conversations the way people think about them: Today, Yesterday, This week, Earlier. */
function groupChats(chats: ChatSummary[]) {
  const startOfToday = new Date();
  startOfToday.setHours(0, 0, 0, 0);
  const day = 24 * 60 * 60 * 1000;
  const groups: { label: string; chats: ChatSummary[] }[] = [
    { label: 'Today', chats: [] }, { label: 'Yesterday', chats: [] },
    { label: 'Previous 7 days', chats: [] }, { label: 'Earlier', chats: [] },
  ];
  for (const chat of chats) {
    const stamp = Date.parse(chat.completed_at ?? chat.created_at ?? '');
    const index = Number.isNaN(stamp) ? 3
      : stamp >= startOfToday.getTime() ? 0
        : stamp >= startOfToday.getTime() - day ? 1
          : stamp >= startOfToday.getTime() - 7 * day ? 2 : 3;
    groups[index].chats.push(chat);
  }
  return groups.filter((group) => group.chats.length > 0);
}

/** A small marker for what needs the user: running, waiting for a reply, needs a look, or unread. */
function ChatMarker({ chat, active }: { chat: ChatSummary; active: boolean }) {
  if (chat.status === 'running') {
    return <Loader2 className="h-3 w-3 shrink-0 animate-spin text-xelora-text-muted" aria-label="Working" />;
  }
  if (chat.status === 'awaiting_approval') {
    return <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-xelora-info" title="Waiting for your reply" aria-label="Waiting for your reply" />;
  }
  if (!chat.is_read && !active) {
    return <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-xelora-green" aria-label="Unread" />;
  }
  return null;
}

const PLAN_LABEL: Record<string, string> = { trial: 'Free trial', starter: 'Starter', professional: 'Professional', business: 'Business' };

export function Sidebar({ collapsed = false }: { collapsed?: boolean }) {
  const pathname = usePathname();
  const router = useRouter();
  const searchParams = useSearchParams();
  const { toggleSidebarCollapsed, setSidebarOpen } = useUIStore();
  const { user, logout } = useAuthStore();
  const [chats, setChats] = useState<ChatSummary[] | null>(null);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const desktop = useIsDesktop();
  const [query, setQuery] = useState('');

  useEffect(() => {
    if (collapsed) return;
    const load = () => listChats().then(setChats).catch(() => setChats([]));
    load();
    window.addEventListener('xelora:chats-updated', load);
    return () => window.removeEventListener('xelora:chats-updated', load);
  }, [collapsed]);

  useEffect(() => {
    getSubscription().then((data) => setUsage(data.usage)).catch(() => setUsage(null));
  }, []);

  const close = () => setSidebarOpen(false);
  const isActive = (href: string) => pathname === href || pathname.startsWith(`${href}/`);
  const activeChat = pathname === '/dashboard/agent' ? searchParams.get('chat') : null;

  const removeChat = async (chat: ChatSummary) => {
    try {
      await deleteChat(chat.id);
      if (activeChat === String(chat.id)) router.replace('/dashboard/agent?new=1');
      window.dispatchEvent(new Event('xelora:chats-updated'));
      toast.success('Conversation deleted.');
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not delete this conversation.');
    }
  };

  const handleLogout = async () => {
    await logout();
    router.push('/login');
  };

  const usageLimit = usage && typeof usage.aiActionsLimit === 'number' ? usage.aiActionsLimit : null;
  const usagePct = usage && usageLimit ? Math.min(100, Math.round((usage.aiActionsUsed / usageLimit) * 100)) : 0;
  const plan = user?.plan ?? 'trial';

  return (
    <aside
      className={cn(
        'flex h-full flex-col border-r border-xelora-border bg-xelora-bg-main text-xelora-text transition-[width] duration-200',
        collapsed ? 'w-[60px]' : 'w-[264px]'
      )}
      aria-label="Main navigation"
    >
      {/* In Xelora Desktop the title bar above carries the logo and the collapse control. */}
      {!desktop && (
      <div className={cn('flex h-14 shrink-0 items-center px-3', collapsed ? 'justify-center' : 'justify-between pl-4')}>
        {!collapsed && (
          <Link href="/dashboard/agent" onClick={close} aria-label="Xelora chat">
            <XeloraLogo size="sm" />
          </Link>
        )}
        <button
          onClick={() => { toggleSidebarCollapsed(); close(); }}
          className="hidden h-8 w-8 items-center justify-center rounded-lg text-xelora-text-muted transition-colors hover:bg-xelora-surface-2 hover:text-xelora-text lg:flex"
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        >
          {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
        </button>
      </div>
      )}

      <div className={cn('px-2.5', desktop && 'pt-3')}>
        <Link
          href="/dashboard/agent?new=1"
          onClick={close}
          title="New chat"
          className={cn(
            'flex h-9 items-center gap-2.5 rounded-lg bg-xelora-text text-sm font-medium text-xelora-surface transition-opacity hover:opacity-90',
            collapsed ? 'justify-center' : 'px-3'
          )}
        >
          <SquarePen className="h-4 w-4 shrink-0" />
          {!collapsed && <span className="flex-1">New chat</span>}
        </Link>
      </div>

      <nav className="mt-4 px-2.5" aria-label="Sections">
        {!collapsed && <p className="px-3 pb-1 text-[11px] font-medium uppercase tracking-wider text-xelora-text-muted">Workspace</p>}
        <ul className="space-y-px">
          {navItems.map(({ href, label, icon: Icon }) => {
            const active = isActive(href);
            return (
              <li key={href}>
                <Link
                  href={href}
                  onClick={close}
                  title={collapsed ? label : undefined}
                  aria-current={active ? 'page' : undefined}
                  className={cn(
                    'relative flex h-8 items-center gap-2.5 rounded-md text-[13px] transition-colors',
                    collapsed ? 'justify-center' : 'px-3',
                    active
                      ? 'bg-xelora-surface-2 font-medium text-xelora-text before:absolute before:left-0 before:top-1.5 before:h-5 before:w-[3px] before:rounded-full before:bg-xelora-green'
                      : 'text-xelora-text-secondary hover:bg-xelora-surface-2 hover:text-xelora-text'
                  )}
                >
                  <Icon className={cn('h-4 w-4 shrink-0', active ? 'text-xelora-text' : 'text-xelora-text-muted')} strokeWidth={1.75} />
                  {!collapsed && label}
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="mt-5 min-h-0 flex-1 overflow-y-auto px-2.5">
        {!collapsed && (
          <section aria-label="Recent conversations">
            <div className="flex items-center justify-between px-3 pb-1">
              <p className="text-[11px] font-medium uppercase tracking-wider text-xelora-text-muted">Conversations</p>
            </div>
            {chats !== null && chats.length > 6 && (
              <div className="relative mb-2 px-1">
                <Search className="pointer-events-none absolute left-3.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-xelora-text-muted" />
                <input
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="Search conversations"
                  aria-label="Search conversations"
                  className="h-8 w-full rounded-md border border-xelora-border bg-xelora-surface pl-8 pr-7 text-[13px] text-xelora-text placeholder:text-xelora-text-muted focus:border-xelora-border-focus focus:outline-none"
                />
                {query && (
                  <button type="button" onClick={() => setQuery('')} aria-label="Clear search" className="absolute right-2.5 top-1/2 -translate-y-1/2 text-xelora-text-muted hover:text-xelora-text">
                    <X className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            )}
            {chats === null ? (
              <div className="space-y-1.5 px-3 py-1" aria-label="Loading conversations">
                {[72, 56, 64].map((width) => (
                  <div key={width} className="h-3 animate-pulse rounded bg-xelora-surface-2" style={{ width: `${width}%` }} />
                ))}
              </div>
            ) : chats.length === 0 ? (
              <p className="px-3 py-1 text-xs leading-5 text-xelora-text-muted">Your conversations will appear here.</p>
            ) : (() => {
              const needle = query.trim().toLowerCase();
              const visible = needle ? chats.filter((chat) => chat.title.toLowerCase().includes(needle)) : chats;
              if (visible.length === 0) {
                return <p className="px-3 py-1 text-xs text-xelora-text-muted">No conversations match “{query}”.</p>;
              }
              return groupChats(visible).map((group) => (
                <div key={group.label} className="pb-2">
                  <p className="px-3 pb-0.5 pt-1.5 text-[11px] text-xelora-text-muted">{group.label}</p>
                  <ul className="space-y-px">
                    {group.chats.map((chat) => {
                      const active = activeChat === String(chat.id);
                      return (
                        <li key={chat.id} className="group relative">
                          <Link
                            href={`/dashboard/agent?chat=${chat.id}`}
                            onClick={close}
                            title={chat.title}
                            aria-current={active ? 'page' : undefined}
                            className={cn(
                              'flex h-8 items-center gap-2 rounded-md px-3 pr-8 text-[13px] transition-colors',
                              active ? 'bg-xelora-surface-2 font-medium text-xelora-text' : 'text-xelora-text-secondary hover:bg-xelora-surface-2 hover:text-xelora-text'
                            )}
                          >
                            <span className="min-w-0 flex-1 truncate">{chat.title}</span>
                            <ChatMarker chat={chat} active={active} />
                          </Link>
                          <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                              <button
                                className="absolute right-1 top-1 flex h-6 w-6 items-center justify-center rounded-md text-xelora-text-muted opacity-0 transition-opacity hover:bg-xelora-border hover:text-xelora-text focus:opacity-100 group-hover:opacity-100"
                                aria-label={`Options for ${chat.title}`}
                              >
                                <MoreHorizontal className="h-4 w-4" />
                              </button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="end" className="w-36">
                              <DropdownMenuItem destructive onSelect={() => void removeChat(chat)}>
                                <Trash2 className="h-4 w-4" /> Delete
                              </DropdownMenuItem>
                            </DropdownMenuContent>
                          </DropdownMenu>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ));
            })()}
          </section>
        )}
      </div>

      {!collapsed && usage && usageLimit !== null && (
        <div className="mx-2.5 mb-2 rounded-lg border border-xelora-border bg-xelora-surface px-3 py-2.5">
          <Link href="/dashboard/usage" onClick={close} className="block">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium text-xelora-text">AI actions</span>
              <span className="tabular-nums text-xelora-text-muted">
                {usage.aiActionsUsed.toLocaleString()} of {usageLimit.toLocaleString()}
              </span>
            </div>
            <div className="mt-2 h-1 overflow-hidden rounded-full bg-xelora-surface-2" role="progressbar" aria-valuenow={usagePct} aria-valuemin={0} aria-valuemax={100}>
              <div className={cn('h-full rounded-full', usagePct >= 90 ? 'bg-xelora-error' : usagePct >= 75 ? 'bg-xelora-warning' : 'bg-xelora-green')} style={{ width: `${usagePct}%` }} />
            </div>
          </Link>
          {plan === 'trial' && (
            <Link href="/dashboard/billing/plans" onClick={close} className="mt-2 inline-block text-xs font-medium text-xelora-green hover:underline">
              Upgrade plan
            </Link>
          )}
        </div>
      )}

      <div className="border-t border-xelora-border p-2.5">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              className={cn('flex w-full items-center gap-2.5 rounded-lg p-1.5 text-left transition-colors hover:bg-xelora-surface-2', collapsed && 'justify-center')}
              aria-label="Account menu"
            >
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-xelora-text text-xs font-semibold text-xelora-surface">
                {getInitials(user?.name ?? 'U')}
              </span>
              {!collapsed && (
                <>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium text-xelora-text">{user?.name ?? 'Account'}</span>
                    <span className="block truncate text-xs text-xelora-text-muted">{PLAN_LABEL[plan] ?? plan}</span>
                  </span>
                  <ChevronsUpDown className="h-4 w-4 shrink-0 text-xelora-text-muted" />
                </>
              )}
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" side="top" className="w-60">
            <DropdownMenuLabel className="font-normal">
              <span className="block truncate text-sm font-medium text-xelora-text">{user?.name}</span>
              <span className="block truncate text-xs text-xelora-text-muted">{user?.email}</span>
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem asChild><Link href="/dashboard/settings" onClick={close}><Settings className="h-4 w-4" /> Settings</Link></DropdownMenuItem>
            <DropdownMenuItem asChild><Link href="/dashboard/billing" onClick={close}><CreditCard className="h-4 w-4" /> Plan and billing</Link></DropdownMenuItem>
            <DropdownMenuItem asChild><Link href="/dashboard/usage" onClick={close}><Activity className="h-4 w-4" /> Usage</Link></DropdownMenuItem>
            <DropdownMenuItem asChild><Link href="/dashboard/notifications" onClick={close}><Bell className="h-4 w-4" /> Notifications</Link></DropdownMenuItem>
            <DropdownMenuItem asChild><Link href="/dashboard/team" onClick={close}><Users className="h-4 w-4" /> Team</Link></DropdownMenuItem>
            <DropdownMenuItem asChild><Link href="/dashboard/devices" onClick={close}><MonitorSmartphone className="h-4 w-4" /> Devices</Link></DropdownMenuItem>
            {!desktop && (
              <DropdownMenuItem asChild><Link href="/download" onClick={close}><Download className="h-4 w-4" /> Get Xelora Desktop</Link></DropdownMenuItem>
            )}
            <DropdownMenuItem asChild><Link href="/dashboard/help" onClick={close}><CircleHelp className="h-4 w-4" /> Help</Link></DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem destructive onSelect={() => void handleLogout()}><LogOut className="h-4 w-4" /> Sign out</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </aside>
  );
}
