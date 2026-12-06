'use client';

import { usePathname } from 'next/navigation';

import { isEcosystemBannerSurface } from '@/lib/ecosystem-banner-surfaces';
import { EcosystemBanner } from '@/vendor/ecosystem-banner';

/**
 * The only mount of the ecosystem banner. It renders on the landing paths in
 * `lib/ecosystem-banner-surfaces.ts` and nowhere else: never in the office, on
 * the sign-in, guest or onboarding pages, or in settings.
 */
export function EcosystemBannerClient() {
  const pathname = usePathname();
  if (!isEcosystemBannerSurface(pathname)) return null;
  return (
    <>
      {/* Room for the fixed banner, so it never covers the end of the page. */}
      <div aria-hidden="true" className="h-8" />
      <EcosystemBanner testId="ecosystem-banner" />
    </>
  );
}
