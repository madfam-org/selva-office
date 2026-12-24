import { Button } from '@selva/ui';
import { useEffect, useRef, type ComponentProps, type FC, type ReactNode } from 'react';

// The day theme turns `text-white` into dark ink, so filled buttons name a text
// colour that stays light, or the accent pair made for both themes. They darken
// on hover: a lighter or see-through fill drops the text under 4.5:1.
const KINDS = {
  primary: { variant: 'default', className: 'bg-accent text-accent-fg hover:bg-indigo-700' },
  approve: { variant: 'approve', className: 'text-emerald-50 hover:bg-emerald-800' },
  danger: { variant: 'deny', className: 'text-red-50' },
  quiet: { variant: 'outline', className: 'border-slate-400 text-ink hover:text-ink' },
} as const;

export type ActionKind = keyof typeof KINDS;

export const ActionButton: FC<ComponentProps<'button'> & { kind: ActionKind }> = ({
  kind,
  type = 'button',
  ...props
}) => (
  <Button
    {...props}
    type={type}
    variant={KINDS[kind].variant}
    className={`h-11 px-4 text-xs normal-case tracking-normal ring-offset-slate-900 md:h-9 ${KINDS[kind].className}`}
  />
);

/** Asks once more, in place, before something that cannot be taken back. */
export const Confirm: FC<{
  question: string;
  children: ReactNode;
  kind: ActionKind;
  confirmLabel: string;
  backLabel: string;
  busy: boolean;
  onConfirm: () => void;
  onBack: () => void;
}> = ({ question, children, kind, confirmLabel, backLabel, busy, onConfirm, onBack }) => {
  const ref = useRef<HTMLDivElement>(null);
  // The question takes focus, not the button, so a second Enter does not confirm it.
  useEffect(() => ref.current?.focus(), []);
  return (
    <div
      ref={ref}
      role="group"
      aria-label={question}
      tabIndex={-1}
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return;
        event.stopPropagation(); // Escape also closes the whole dashboard
        onBack();
      }}
      className="space-y-3 bg-slate-900 p-3"
    >
      <div className="max-w-[70ch] space-y-1 text-sm leading-6">
        <p className="font-semibold text-ink">{question}</p>
        <p className="text-slate-300">{children}</p>
      </div>
      <div className="flex flex-wrap gap-4 p-1">
        <ActionButton kind={kind} disabled={busy} onClick={onConfirm}>
          {confirmLabel}
        </ActionButton>
        <ActionButton kind="quiet" disabled={busy} onClick={onBack}>
          {backLabel}
        </ActionButton>
      </div>
    </div>
  );
};

/** Says why the approve and deny buttons are missing, for people who cannot use them. */
export const Notice: FC<{ children: ReactNode; action?: ReactNode }> = ({ children, action }) => (
  <div className="flex flex-wrap items-center gap-3 bg-slate-800 px-3 py-2.5 text-sm leading-6 text-ink">
    <p className="max-w-[70ch]">{children}</p>
    {action}
  </div>
);
