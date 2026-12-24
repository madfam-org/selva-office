/**
 * Why a Janua sign-in came back to /login. The callback puts the code in
 * `?sso_error=`; the page shows the sentence and never the text of the address.
 */
const MESSAGES = {
  access_denied: 'Sign-in was cancelled. You can try again.',
  invalid_state: 'That sign-in expired or was opened in another tab. Try again.',
  provider_unreachable: 'The sign-in service did not answer. Wait a minute, then try again.',
  session_refused:
    'Janua signed you in, but Selva could not open your session. Try once more. If it happens again, tell your Selva administrator.',
  session_too_large:
    'Janua signed you in, but your session is too large for the browser to keep. Tell your Selva administrator.',
  provider_error: 'Janua could not finish the sign-in. Try again.',
  missing_code: 'Janua could not finish the sign-in. Try again.',
  exchange_failed: 'Janua could not finish the sign-in. Try again.',
} as const;

export type SignInError = keyof typeof MESSAGES;

export function signInErrorMessage(code: string | null): string | null {
  if (!code) return null;
  return Object.hasOwn(MESSAGES, code) ? MESSAGES[code as SignInError] : MESSAGES.provider_error;
}
