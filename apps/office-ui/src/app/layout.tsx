import type { Metadata } from 'next';
import { Suspense } from 'react';
import { Inter, Press_Start_2P } from 'next/font/google';
import { JanuaProvider } from '@janua/nextjs-sdk';
import { PostHogPageViews } from '@/components/PostHogPageViews';
import { ServiceWorkerRegistrar } from '@/components/ServiceWorkerRegistrar';
import { EcosystemBannerClient } from '@/components/EcosystemBannerClient';
import { ThemeProvider } from '@/components/ThemeProvider';
import { buildPreviewCard } from '@/lib/seo/preview-card';
import { THEME_INIT_SCRIPT } from '@/lib/theme-init';
import './globals.css';

const inter = Inter({
  subsets: ['latin'],
  variable: '--font-inter',
});

const pressStart2P = Press_Start_2P({
  weight: '400',
  subsets: ['latin'],
  variable: '--font-pixel',
  display: 'swap',
});

const previewCard = buildPreviewCard();

export const metadata: Metadata = {
  title: {
    default: 'Selva — AI Workforce',
    template: '%s | Selva',
  },
  description: 'Your AI workforce, alive in a virtual office. 10 specialized agents building, researching, and deploying under your control.',
  openGraph: {
    siteName: 'Selva by MADFAM',
    images: previewCard.openGraphImages,
  },
  twitter: previewCard.twitter,
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html
      lang="en"
      data-theme="night"
      className={`${inter.variable} ${pressStart2P.variable}`}
      suppressHydrationWarning
    >
      <head>
        <link rel="manifest" href="/manifest.json" />
        <meta name="theme-color" content="#2a2218" />
        <meta name="apple-mobile-web-app-capable" content="yes" />
        <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
        <link rel="apple-touch-icon" href="/assets/icons/icon-192.png" />
        {/* Stamp the resolved day/night theme before first paint. */}
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body className="min-h-screen font-sans">
        <ServiceWorkerRegistrar />
        {/* Keep the page out of this boundary: on a prerendered page its
            contents are missing from the server HTML. */}
        <Suspense>
          <PostHogPageViews />
        </Suspense>
        <JanuaProvider
          config={{ baseURL: process.env.NEXT_PUBLIC_JANUA_ISSUER_URL ?? '' }}
        >
          <ThemeProvider>
            {children}
            <EcosystemBannerClient />
          </ThemeProvider>
        </JanuaProvider>
      </body>
    </html>
  );
}
