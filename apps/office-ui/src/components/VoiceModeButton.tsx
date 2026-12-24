'use client';

import type { VoiceMode } from '@/hooks/useVoiceMode';
import { VOICE_MODE_SHORT_LABELS } from '@/lib/voice-mode-labels';

interface VoiceModeButtonProps {
  mode: VoiceMode;
  onClick: () => void;
  /** Looks and position come from the row it sits in. It never positions itself:
   *  a fixed corner button covered the controls of both office views. */
  className: string;
}

/** Shows how messages sent on the person's behalf are signed, and opens the change dialog. */
export function VoiceModeButton({ mode, onClick, className }: VoiceModeButtonProps) {
  const label = `Voice: ${VOICE_MODE_SHORT_LABELS[mode]}`;
  return (
    <button
      type="button"
      onClick={onClick}
      className={className}
      aria-label={`${label}. Change how messages sent for you are signed`}
      aria-haspopup="dialog"
    >
      {label}
    </button>
  );
}
