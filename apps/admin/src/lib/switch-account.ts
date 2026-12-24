/**
 * Where "Use another account" goes: the SSO route, asking Janua for its
 * account chooser, then back to `redirect` (the SSO route re-checks it).
 */
export function switchAccountUrl(redirect: string): string {
  return `/api/auth/sso?${new URLSearchParams({ switch: '1', redirect })}`;
}
