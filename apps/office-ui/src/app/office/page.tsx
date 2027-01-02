'use client';

import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';

import { OfficeExperience } from '@/components/OfficeExperience';
import { PreJoinScreen, shouldSkipPreJoin } from '@/components/PreJoinScreen';
import { VoiceModeChangeModal } from '@/components/VoiceModeChangeModal';
import { useVoiceMode, type VoiceMode } from '@/hooks/useVoiceMode';

export default function OfficePage() {
  const router = useRouter();
  const { status, loading, failureStatus, refresh } = useVoiceMode();
  const [modalOpen, setModalOpen] = useState(false);
  // The dialog saves through its own copy of the hook. Reloading the status here
  // would show the loading screen and drop the person out of the room.
  const [changedMode, setChangedMode] = useState<VoiceMode | null>(null);
  const [preJoinDone, setPreJoinDone] = useState(false);

  useEffect(() => {
    // A warm session reaches this page without any server redirects. Consume
    // the entry flag so reloading or sharing the page remains an ordinary visit.
    if (window.location.search === '?sso=1') {
      window.history.replaceState(window.history.state, '', '/office');
    }
    // Read the skip preference client-side only (SSR-safe).
    setPreJoinDone(shouldSkipPreJoin());
  }, []);

  useEffect(() => {
    if (!loading && status && !status.onboarding_complete) {
      router.replace('/onboarding');
    }
  }, [loading, status, router]);

  if (!loading && !status) {
    return (
      <main className="flex min-h-dvh items-center justify-center bg-surface px-5 text-ink">
        <div className="w-full max-w-sm space-y-4">
          <h1 className="text-2xl font-bold tracking-tight">Selva Office</h1>
          <p role="alert" className="leading-6">
            {failureStatus === 401
              ? 'Your session expired. Sign in again to open the office.'
              : failureStatus === 403
                ? 'This account does not have access to the office. Check with your administrator.'
                : 'We couldn’t check your office access. Try again in a moment.'}
          </p>
          <div className="flex flex-wrap gap-3">
            {failureStatus !== 401 && failureStatus !== 403 && (
              <button
                type="button"
                className="min-h-11 rounded-lg bg-accent px-4 font-medium text-accent-fg hover:bg-accent-hover"
                onClick={() => void refresh()}
              >
                Try again
              </button>
            )}
            <a
              className="inline-flex min-h-11 items-center rounded-lg border border-edge px-4 font-medium hover:bg-surface-raised"
              href="/login?redirect=%2Foffice"
            >
              Sign in
            </a>
          </div>
        </div>
      </main>
    );
  }

  if (loading || !status?.onboarding_complete) {
    return (
      <main className="flex min-h-dvh items-center justify-center bg-surface text-ink-muted">
        <p role="status">{loading ? 'Loading office…' : 'Redirecting to onboarding…'}</p>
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
