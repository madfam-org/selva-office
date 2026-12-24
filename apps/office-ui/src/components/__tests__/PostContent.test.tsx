import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { PostContent } from '../campaigns/PostContent';
import { readPost } from '../campaigns/post';

/** What the worker sends for each platform (`_build_tool_kwargs`). */
describe('readPost', () => {
  const detail = (payload: Record<string, unknown>, label: string, persona?: string) =>
    readPost(payload, persona).details.find((d) => d.label === label)?.value;

  it('takes the text from the field the worker takes it from', () => {
    expect(readPost({ platform: 'bluesky', text: 'a', status: 'b' }).text).toBe('a');
    expect(readPost({ platform: 'X', status: 'b' })).toMatchObject({ platform: 'X', text: 'b' });
    expect(readPost({ platform: 'linkedin', body: 'c' }).text).toBe('c');
    expect(readPost({ platform: 'reddit', subreddit: 's', title: 't', body: 'd' }).text).toBe('d');
    // Mastodon reads `status` only, so a `text` field is not what goes out.
    const mastodon = readPost({ platform: 'mastodon', instance: 'm.example', text: 'ignored' });
    expect(mastodon.text).toBe('');
    expect(mastodon.missing).toEqual(['text']);
  });

  it('names the account: the post, then the payload, then the default', () => {
    expect(detail({ platform: 'bluesky', persona_id: 'news' }, 'Account', 'heraldo')).toBe('heraldo');
    expect(detail({ platform: 'bluesky', persona_id: 'news' }, 'Account')).toBe('news');
    expect(detail({ platform: 'bluesky' }, 'Account')).toBe('default');
  });

  it('shows where a post lands', () => {
    expect(detail({ platform: 'mastodon', instance: 'm.example', status: 'x' }, 'Server')).toBe('m.example');
    expect(detail({ platform: 'reddit', subreddit: 'mexico' }, 'Subreddit')).toBe('mexico');
  });
});

describe('PostContent', () => {
  it('shows platform, account and the whole text', () => {
    render(<PostContent payload={{ platform: 'bluesky', text: 'Line one\nLine two' }} personaId="news" />);
    expect(screen.getByText('Bluesky')).toBeInTheDocument();
    expect(screen.getByText('news')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Post text' }).textContent).toBe('Line one\nLine two');
    expect(screen.getByText(/adds a line saying an AI agent posted it/)).toBeInTheDocument();
  });

  it('hides nothing from an approver when it does not know the platform', () => {
    render(<PostContent payload={{ platform: 'fax', number: '555' }} />);
    expect(screen.getByRole('region', { name: 'Post text' })).toHaveTextContent('"number": "555"');
    expect(screen.getByText(/Selva cannot send this post/)).toBeInTheDocument();
  });

  it('says that an email row queued earlier cannot go out', () => {
    render(<PostContent payload={{ platform: 'email', to: 'team@example.test', body: 'Hi' }} />);
    expect(screen.getByText('Email')).toBeInTheDocument();
    expect(screen.getByText(/Selva cannot send this post/)).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Post text' })).toHaveTextContent('team@example.test');
  });

  it('renders markup in a post as text', () => {
    render(<PostContent payload={{ platform: 'bluesky', text: '<img src=x>' }} />);
    expect(screen.getByText('<img src=x>')).toBeInTheDocument();
    expect(document.querySelector('img')).toBeNull();
  });
});
