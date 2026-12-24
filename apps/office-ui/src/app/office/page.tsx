'use client';

import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';

import { OfficeExperience } from '@/components/OfficeExperience';
import { PreJoinScreen, shouldSkipPreJoin } from '@/components/PreJoinScreen';
import { VoiceModeChangeModal } from '@/components/VoiceModeChangeModal';
import { useVoiceMode, type VoiceMode } from '@/hooks/useVoiceMode';

export default function OfficePage() {
  const router = useRouter();
  const { status, loading } = useVoiceMode();
  const [modalOpen, setModalOpen] = useState(false);
  // The dialog saves through its own copy of the hook. Reloading the status here
  // would show the loading screen and drop the person out of the room.
  const [changedMode, setChangedMode] = useState<VoiceMode | null>(null);
  const [preJoinDone, setPreJoinDone] = useState(false);

  useEffect(() => {
    // Read the skip preference client-side only (SSR-safe).
    setPreJoinDone(shouldSkipPreJoin());
  }, []);

  useEffect(() => {
    if (!loading && status && !status.onboarding_complete) {
      router.replace('/onboarding');
    }
  }, [loading, status, router]);

  if (loading || !status?.onboarding_complete) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-400">
        {loading ? 'Loading office…' : 'Redirecting to onboarding…'}
      </main>
    );
  }

  if (!preJoinDone) {
    return (
      <PreJoinScreen
        spaceName="the office"
        onJoin={() => setPreJoinDone(true)}
      />
    );
  }

  return (
    <>
      <OfficeExperience
        mode="live"
        voiceMode={changedMode ?? status.voice_mode}
        onChangeVoiceMode={() => setModalOpen(true)}
      />
      <VoiceModeChangeModal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        onChanged={(next) => setChangedMode(next.voice_mode)}
      />
    </>
  );
}
