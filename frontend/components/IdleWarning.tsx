'use client';
import { useEffect, useRef, useState } from 'react';
import { Button } from './ui/Button';
import { Dialog } from './ui/Dialog';
import { IDLE_LIMIT_MS, idlePhase, markActivity, readLastActivity, secondsLeft, signOutForIdle } from '../lib/idle';

const ACTIVITY_EVENTS = ['keydown', 'pointerdown', 'touchstart', 'scroll'] as const;
const THROTTLE_MS = 15_000;   // write the shared timestamp at most every 15 s

// Shown on signed-in pages (rendered by Nav). Input resets the idle clock until the warning is up; from then on
// only "Stay signed in" does, so a stray mouse move cannot silently keep an unattended session open.
export default function IdleWarning({ limitMs = IDLE_LIMIT_MS }: { limitMs?: number }) {
  const [warning, setWarning] = useState(false);
  const [left, setLeft] = useState(0);
  const warningRef = useRef(false);
  const lastWrite = useRef(0);

  useEffect(() => {
    if (!localStorage.getItem('token')) return;
    markActivity(Date.now());
    const onActivity = () => {
      if (warningRef.current) return;
      const now = Date.now();
      if (now - lastWrite.current < THROTTLE_MS) return;
      lastWrite.current = now;
      markActivity(now);
    };
    ACTIVITY_EVENTS.forEach(e => window.addEventListener(e, onActivity, { passive: true }));
    const tick = () => {
      const now = Date.now();
      const last = readLastActivity(now);
      const phase = idlePhase(now, last, limitMs);
      if (phase === 'expired') { signOutForIdle(); return; }
      warningRef.current = phase === 'warning';
      setWarning(phase === 'warning');
      setLeft(secondsLeft(now, last, limitMs));
    };
    const timer = window.setInterval(tick, 1000);
    return () => {
      window.clearInterval(timer);
      ACTIVITY_EVENTS.forEach(e => window.removeEventListener(e, onActivity));
    };
  }, [limitMs]);

  const stay = () => {
    const now = Date.now();
    lastWrite.current = now;
    markActivity(now);
    warningRef.current = false;
    setWarning(false);
  };
  const minutes = Math.floor(left / 60);
  const seconds = String(left % 60).padStart(2, '0');

  return (
    <Dialog open={warning} onClose={stay} title="Are you still there?" role="alertdialog"
      description={`For your patients' privacy you will be signed out in ${minutes}:${seconds}.`}
      footer={<>
        <Button variant="primary" onClick={stay}>Stay signed in</Button>
        <Button onClick={signOutForIdle}>Sign out now</Button>
      </>} />
  );
}
