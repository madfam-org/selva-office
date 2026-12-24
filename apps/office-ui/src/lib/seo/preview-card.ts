import type { Metadata } from 'next';
import { getSiteConfig, type SiteConfig } from '@/lib/site-config';

/**
 * The picture a chat or a social network shows next to a selva.town link.
 *
 * The file name carries a version because link previews and the CDN keep their
 * copy: a new picture ships under a new name (selva-card-v2.png). The .png
 * extension also keeps it outside the auth middleware (see the matcher in
 * src/middleware.ts).
 */
export const PREVIEW_CARD_PATH = '/assets/selva-card-v1.png';

const PREVIEW_CARD_ALT =
  'Selva: autonomous agent platform. A desk in a clearing with an agent at work beside it.';

/**
 * The one definition of the picture's tags. app/layout.tsx applies it to every
 * page. A page that sets its own `openGraph` (or `twitter`) replaces the
 * layout's whole block, so it must add `images` from here again.
 */
export function buildPreviewCard(config: SiteConfig = getSiteConfig()) {
  const url = new URL(PREVIEW_CARD_PATH, config.marketingUrl).toString();
  return {
    openGraphImages: [{ url, width: 1200, height: 630, type: 'image/png', alt: PREVIEW_CARD_ALT }],
    // No title or description: Next.js fills them from the page's openGraph.
    twitter: {
      card: 'summary_large_image',
      images: [{ url, alt: PREVIEW_CARD_ALT }],
    },
  } satisfies {
    openGraphImages: NonNullable<Metadata['openGraph']>['images'];
    twitter: Metadata['twitter'];
  };
}
