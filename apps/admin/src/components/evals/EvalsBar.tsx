import Link from 'next/link';

/**
 * The one bar of the Evals area. A page puts its title, the run it is about and
 * its own controls here, so no second bar is needed under it. With `back`, a
 * phone shows the way back in place of the product name.
 */
export function EvalsBar({
  title,
  label,
  back,
  children,
}: {
  title?: string;
  label?: string;
  back?: { href: string; label: string };
  children?: React.ReactNode;
}) {
  return (
    <header className="flex h-14 shrink-0 items-center gap-3 border-b-2 border-black bg-indigo-950 px-4 sm:gap-4 sm:px-6">
      {back && (
        <Link
          href={back.href}
          className="-ml-2 inline-flex min-h-[2.75rem] items-center gap-1 px-2 font-mono text-xs font-bold uppercase tracking-wider text-indigo-100 hover:text-white lg:hidden"
        >
          <svg width="10" height="12" viewBox="0 0 10 12" aria-hidden="true" focusable="false">
            <path d="M7.5 1.5 3 6l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="2" />
          </svg>
          {back.label}
        </Link>
      )}
      <Link
        href="/"
        className={`whitespace-nowrap font-mono text-sm font-bold uppercase tracking-widest text-indigo-300 hover:text-white ${
          back ? 'hidden lg:block' : title ? 'hidden sm:block' : ''
        }`}
      >
        Selva Admin
      </Link>
      <Link
        href="/evals"
        className={`font-mono text-xs uppercase tracking-wider text-indigo-200 hover:text-white ${
          title ? 'hidden lg:block' : ''
        }`}
      >
        Evals
      </Link>
      {title && (
        <h1 className="whitespace-nowrap font-mono text-sm font-bold uppercase tracking-widest text-white">
          {title}
        </h1>
      )}
      {label && (
        <p className="hidden min-w-0 truncate font-mono text-xs text-indigo-200 md:block">
          {label}
        </p>
      )}
      {children && <div className="ml-auto flex shrink-0 items-center gap-3">{children}</div>}
    </header>
  );
}

/** Cases ruled out of cases owed: one stepped cell a case while they fit, a bar beyond that. */
export function RuledMeter({ ruled, total }: { ruled: number; total: number }) {
  const cells = total > 0 && total <= 40;
  return (
    <div
      role="progressbar"
      aria-label="Cases ruled"
      aria-valuemin={0}
      aria-valuemax={total}
      aria-valuenow={ruled}
      className={total > 12 ? 'hidden sm:block' : ''}
    >
      {cells ? (
        <div className="flex gap-0.5">
          {Array.from({ length: total }, (_, index) => (
            <span
              key={index}
              className={`h-2.5 w-1.5 ${index < ruled ? 'bg-indigo-300' : 'bg-indigo-800'}`}
            />
          ))}
        </div>
      ) : (
        <div className="h-2.5 w-32 bg-indigo-800">
          <div
            className="h-full bg-indigo-300"
            style={{ width: total ? `${(ruled / total) * 100}%` : '0%' }}
          />
        </div>
      )}
    </div>
  );
}
