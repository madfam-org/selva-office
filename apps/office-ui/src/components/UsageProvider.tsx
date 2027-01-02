'use client';

import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { useTheme } from './ThemeProvider';

const ORIGIN = /^https:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;
const FILE = /^[0-9a-f]{64}\.(?:svg|webp|png)$/;

interface Variant {
  file: string;
  treatment: 'bare' | 'tile';
}

function variant(input: unknown): Variant | null {
  if (!input || typeof input !== 'object') return null;
  const { file, treatment } = input as Partial<Variant>;
  if (typeof file !== 'string' || !FILE.test(file)) return null;
  return treatment === 'tile' || treatment === 'bare' ? { file, treatment } : null;
}

function Artwork({ src, tiled, name }: { src: string | null; tiled: boolean; name: string }) {
  const [failed, setFailed] = useState(false);
  const check = useCallback((image: HTMLImageElement | null) => {
    if (image?.complete && !image.naturalWidth && image.getAttribute('src')) setFailed(true);
  }, []);

  if (!src || failed) {
    const initial = /[\p{L}\p{N}]/u.exec(name)?.[0] ?? '?';
    return (
      <span
        aria-hidden="true"
        className="grid size-5 shrink-0 place-items-center rounded bg-slate-700 font-semibold text-white"
      >
        {initial}
      </span>
    );
  }
  return (
    // The source is already a small immutable asset. Set the request policy before src.
    // eslint-disable-next-line @next/next/no-img-element
    <img
      ref={check}
      alt=""
      aria-hidden="true"
      width={20}
      height={20}
      className={`size-5 shrink-0 rounded object-contain${tiled ? ' bg-[#fff] p-0.5' : ''}`}
      loading="lazy"
      decoding="async"
      referrerPolicy="no-referrer"
      crossOrigin="anonymous"
      onError={() => setFailed(true)}
      src={src}
    />
  );
}

interface UsageProviderProps {
  provider: string;
  mark: unknown;
  children: ReactNode;
}

/** Always keep the original registration and model visible. */
export function UsageProvider({ provider, mark, children }: UsageProviderProps) {
  const origin = process.env.NEXT_PUBLIC_METRICS_MARK_ORIGIN;
  if (!origin || origin.length > 261 || !ORIGIN.test(origin)) return children;
  if (!mark || typeof mark !== 'object') return children;
  const value = mark as Record<string, unknown>;
  const name = value.name;
  const expires = value.expires_at;
  if (
    value.provider !== provider ||
    typeof name !== 'string' ||
    !name.trim() ||
    name.length > 100 ||
    typeof expires !== 'number' ||
    !Number.isSafeInteger(expires)
  ) {
    return children;
  }

  const light = variant(value.light);
  const dark = light && value.dark != null ? variant(value.dark) : light;
  return (
    <ProviderLabel
      key={`${provider}:${expires}`}
      name={name}
      origin={origin}
      light={light}
      dark={dark}
      expires={expires * 1000}
    >
      {children}
    </ProviderLabel>
  );
}

function ProviderLabel({
  name,
  origin,
  light,
  dark,
  expires,
  children,
}: {
  name: string;
  origin: string;
  light: Variant | null;
  dark: Variant | null;
  expires: number;
  children: ReactNode;
}) {
  const { resolved } = useTheme();
  const [expired, setExpired] = useState(() => {
    const remaining = expires - Date.now();
    return remaining <= 0 || remaining > 300_000;
  });
  useEffect(() => {
    if (expired) return;
    const timer = window.setTimeout(() => setExpired(true), Math.max(0, expires - Date.now()));
    return () => window.clearTimeout(timer);
  }, [expired, expires]);
  if (expired) return children;

  const image = resolved === 'day' ? light : dark;
  const src = image ? `${origin}/m/${image.file}` : null;
  return (
    <span className="flex min-w-0 items-center gap-2">
      <Artwork key={`${name}:${src}`} src={src} name={name} tiled={image?.treatment === 'tile'} />
      <span className="min-w-0 whitespace-normal [overflow-wrap:anywhere]">
        <span className="block text-xs font-semibold text-white">{name}</span>
        {children}
      </span>
    </span>
  );
}
