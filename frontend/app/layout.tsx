import type { Metadata } from 'next';
import { Inter } from 'next/font/google';
import './globals.css';
import '../components/ui/ui.css';
import { ToastProvider } from '../components/ui/Toast';
import { THEME_INIT_SCRIPT } from '../lib/theme';
import { DEID_INIT_SCRIPT } from '../lib/deidentified';

const inter = Inter({ subsets: ['latin'] });

// The fallback title; each route's layout.tsx gives its own ("<screen> | PredictiveCare").
export const metadata: Metadata = {
  title: 'PredictiveCare',
  description: 'Intelligent Patient Health Forecasting',
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  // suppressHydrationWarning covers only the attributes of <html> and <body> themselves
  // (it is one level deep). Browser extensions such as Grammarly, Dark Reader and
  // password managers write attributes onto these two elements before React hydrates,
  // which React reports as a hydration mismatch. Everything inside still hydrates strictly. It also covers the
  // data-theme and data-deidentified attributes that the inline scripts below set on <html> before first paint.
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
        <script dangerouslySetInnerHTML={{ __html: DEID_INIT_SCRIPT }} />
      </head>
      <body className={inter.className} suppressHydrationWarning>
        <ToastProvider>{children}</ToastProvider>
      </body>
    </html>
  );
}
