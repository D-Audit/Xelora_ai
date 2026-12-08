import Link from 'next/link';
import { XeloraLogo } from '@/components/ui/xelora-logo';
import { site } from '@/lib/site';
import { SiteNotice } from '@/components/marketing/site-notice';

const footerColumns = [
  {
    heading: 'Product',
    links: [
      { label: 'Features', href: '/#product' },
      { label: 'How it works', href: '/#how-it-works' },
      { label: 'Pricing', href: '/pricing' },
      { label: 'Download for Windows', href: '/download' },
    ],
  },
  {
    heading: 'Trust',
    links: [
      { label: 'Security', href: '/security' },
      { label: 'Status', href: '/status' },
    ],
  },
  {
    heading: 'Company',
    links: [
      { label: 'Contact', href: '/contact' },
      { label: 'Sign in', href: '/login' },
    ],
  },
  {
    heading: 'Legal',
    links: [
      { label: 'Terms of Service', href: '/terms' },
      { label: 'Privacy Policy', href: '/privacy' },
      { label: 'Acceptable Use', href: '/acceptable-use' },
      { label: 'Cookie Policy', href: '/cookies' },
    ],
  },
];

const socialLinks = [
  {
    label: 'Xelora on X',
    href: site.social.x,
    icon: (
      <svg viewBox="0 0 24 24" className="h-4 w-4" fill="currentColor" aria-hidden="true">
        <path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z" />
      </svg>
    ),
  },
  {
    label: 'Xelora on Instagram',
    href: site.social.instagram,
    icon: (
      <svg viewBox="0 0 24 24" className="h-[18px] w-[18px]" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
        <rect x="3" y="3" width="18" height="18" rx="5" />
        <circle cx="12" cy="12" r="4" />
        <circle cx="17.2" cy="6.8" r="0.6" fill="currentColor" />
      </svg>
    ),
  },
];

export function MarketingFooter() {
  return (
    <footer className="border-t border-xelora-border bg-white">
      <SiteNotice />
      <div className="mx-auto max-w-6xl px-4 pb-10 pt-14 sm:px-6 lg:px-8">
        <div className="grid gap-10 lg:grid-cols-[1.4fr_repeat(4,1fr)]">
          <div>
            <XeloraLogo size="sm" />
            <p className="mt-3 max-w-xs text-sm leading-relaxed text-xelora-text-secondary">{site.tagline}</p>
            <ul className="-ml-2 mt-4 flex gap-1">
              {socialLinks.map((link) => (
                <li key={link.href}>
                  <a
                    href={link.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label={link.label}
                    title={link.label}
                    className="flex h-9 w-9 items-center justify-center rounded-lg text-xelora-text-secondary transition-colors hover:bg-xelora-surface-2 hover:text-xelora-text"
                  >
                    {link.icon}
                  </a>
                </li>
              ))}
            </ul>
          </div>
          {footerColumns.map((column) => (
            <div key={column.heading}>
              <h3 className="text-xs font-semibold text-xelora-text">{column.heading}</h3>
              <ul className="mt-3 space-y-2.5">
                {column.links.map((link) => (
                  <li key={link.href}>
                    <Link href={link.href} className="text-sm text-xelora-text-secondary transition-colors hover:text-xelora-text">
                      {link.label}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
        <div className="mt-12 flex flex-col gap-2 border-t border-xelora-border pt-6 text-xs text-xelora-text-muted sm:flex-row sm:items-center sm:justify-between">
          <p>© {new Date().getFullYear()} {site.legalName}. All rights reserved.</p>
          <p>Microsoft and Excel are trademarks of the Microsoft group of companies. Xelora is not affiliated with Microsoft.</p>
        </div>
      </div>
    </footer>
  );
}
