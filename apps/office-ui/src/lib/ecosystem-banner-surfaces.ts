/**
 * Where the MADFAM ecosystem banner may render in this app.
 *
 * Standing rule (2026-12-06): the banner never shows inside the app. That means
 * no office screen, no sign-in, guest-join or onboarding page, no settings or
 * admin page, and no demo of the office. It may show only on the landing paths
 * listed here, and a path that is not listed renders none (default-deny), so a
 * new route is banner-free until someone adds it on purpose.
 *
 * `/` is safe to list: on the app host the middleware redirects it to `/office`
 * before anything renders, so it is the landing page only.
 *
 * `src/__tests__/ecosystem-banner-surfaces.test.ts` pins this list: adding a
 * path here fails CI until the test is changed too, and an app path can never
 * be added.
 */
export const ECOSYSTEM_BANNER_LANDING_PATHS: readonly string[] = ['/', '/pricing'];

export function isEcosystemBannerSurface(pathname: string | null | undefined): boolean {
  if (!pathname) return false;
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  return ECOSYSTEM_BANNER_LANDING_PATHS.includes(path);
}
