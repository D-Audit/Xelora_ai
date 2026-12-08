import type { Metadata } from 'next';
import { Inclusive_Sans } from 'next/font/google';
import './globals.css';
import { Toaster } from 'sonner';
import { ThemeProvider } from '@/components/theme-provider';
import { DesktopShell } from '@/components/desktop/desktop-shell';

const inclusiveSans = Inclusive_Sans({
  subsets: ['latin'],
  variable: '--font-app',
  display: 'swap',
});

export const metadata: Metadata = {
  title: {
    default: 'Xelora - Automate spreadsheets. Stay in control.',
    template: '%s | Xelora',
  },
  description:
    'Xelora helps you clean data, generate formulas, create reports, and automate repetitive spreadsheet workflows while keeping every change visible, editable, and reversible.',
  keywords: ['spreadsheet automation', 'excel automation', 'data cleaning', 'formula generator', 'workflow automation'],
  openGraph: {
    title: 'Xelora - Automate spreadsheets. Stay in control.',
    description: 'Spreadsheet automation that keeps you in control.',
    type: 'website',
  },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={inclusiveSans.variable} suppressHydrationWarning>
      <body>
        <ThemeProvider defaultTheme="dark" enableSystem>
          <DesktopShell />
          {children}
          <Toaster position="bottom-right" richColors closeButton />
        </ThemeProvider>
      </body>
    </html>
  );
}
