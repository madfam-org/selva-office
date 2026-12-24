/**
 * What the worker sends for a queued or recurring post, read from its payload
 * with the same rules as `_build_tool_kwargs` in
 * `apps/workers/selva_workers/jobs/social_post_executor.py`. A person approves
 * what this returns, so change both together.
 */
import type { SocialPlatform } from './types';

export interface PostDetail {
  label: string;
  value: string;
}

export interface PostSummary {
  /** For example "Bluesky". */
  platform: string;
  /** Account and destination, then anything else the platform receives. */
  details: PostDetail[];
  text: string;
  /** What Selva adds to the text when it sends the post. */
  addition: string | null;
  /** Fields the platform needs and the payload lacks: the worker refuses the post. */
  missing: string[];
}

/**
 * The longest text each platform takes: its own limit less the disclosure line
 * Selva adds. The API queues a longer one, and the worker then fails to send it.
 */
export const TEXT_LIMITS: Record<SocialPlatform, number> = {
  bluesky: 255,
  mastodon: 418,
  reddit: 39_900,
};

/** Characters as the platforms count them: an emoji is one, not two. */
export function lengthOf(text: string): number {
  return [...text].length;
}

const PLATFORM_LABELS: Record<string, string> = {
  bluesky: 'Bluesky',
  email: 'Email',
  linkedin: 'LinkedIn',
  mastodon: 'Mastodon',
  reddit: 'Reddit',
  twitter: 'X',
  x: 'X',
};

const DISCLOSURE = 'a line saying an AI agent posted it on behalf of MADFAM';

function show(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value);
}

export function readPost(
  payload: Record<string, unknown>,
  personaId?: string | null,
): PostSummary {
  const platform = String(payload.platform ?? '').trim().toLowerCase();
  const persona = show(personaId || payload.persona_id || 'default');
  const details: PostDetail[] = [];
  const missing: string[] = [];

  /** The first of `keys` the payload fills, as the worker picks it. */
  const pick = (name: string, ...keys: string[]): string => {
    const key = keys.find((candidate) => payload[candidate]);
    if (!key) missing.push(name);
    return key ? show(payload[key]) : '';
  };
  const add = (label: string, value: string) => {
    if (value) details.push({ label, value });
  };
  const addOptional = (label: string, key: string) => {
    if (payload[key] !== undefined && payload[key] !== null) add(label, show(payload[key]));
  };
  const summary = (text: string, addition: string | null): PostSummary => ({
    platform: PLATFORM_LABELS[platform] ?? (platform || 'Unknown platform'),
    details,
    text,
    addition,
    missing,
  });

  switch (platform) {
    case 'bluesky':
    case 'x':
    case 'twitter':
      add('Account', persona);
      return summary(pick('text', 'text', 'status'), DISCLOSURE);
    case 'linkedin':
      add('Account', persona);
      return summary(pick('text', 'text', 'status', 'body'), DISCLOSURE);
    case 'mastodon':
      add('Account', persona);
      add('Server', pick('server', 'instance'));
      add('Visibility', show(payload.visibility || 'unlisted'));
      addOptional('Content warning', 'content_warning');
      addOptional('Sensitive', 'sensitive');
      return summary(pick('text', 'status'), `${DISCLOSURE}, unless the server's policy waives it`);
    case 'reddit':
      add('Account', "Selva's Reddit account");
      add('Subreddit', pick('subreddit', 'subreddit'));
      add('Title', pick('title', 'title'));
      return summary(
        pick('text', 'body'),
        `${DISCLOSURE}, unless the subreddit's policy waives it`,
      );
    default:
      // Email, which the queue does not send, or an unknown platform. Nothing is
      // hidden: the whole payload shows.
      missing.push('a platform Selva can post to');
      return summary(JSON.stringify(payload, null, 2), null);
  }
}
