'use client';

import { useEffect, useRef } from 'react';

/**
 * Keeps what someone typed into a server-rendered input before React took over
 * the page. React starts from its own state, so without this the text is
 * ignored, or cleared by the next render. Put the returned ref on the input;
 * `setValue` must be a state setter.
 */
export function useEarlyInput(setValue: (value: string) => void) {
  const ref = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const typed = ref.current?.value;
    if (typed) setValue(typed);
  }, [setValue]);

  return ref;
}
