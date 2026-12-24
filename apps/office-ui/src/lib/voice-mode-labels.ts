import type { VoiceMode } from '@/hooks/useVoiceMode';

/** Full names, used where a person chooses between the options. */
export const VOICE_MODE_LABELS: Record<VoiceMode, string> = {
  user_direct: 'Send as me (no AI disclosure)',
  dyad_selva_plus_user: 'Co-branded: Selva on behalf of me',
  agent_identified: 'Selva agent identifies itself',
};

/** Short names, for the office button that shows the current choice. */
export const VOICE_MODE_SHORT_LABELS: Record<VoiceMode, string> = {
  user_direct: 'As me',
  dyad_selva_plus_user: 'Co-branded',
  agent_identified: 'Selva agent',
};
