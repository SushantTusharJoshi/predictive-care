import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import IdleWarning from '../components/IdleWarning';
import { IDLE_LIMIT_MS, LAST_ACTIVITY_KEY, WARN_BEFORE_MS, idlePhase, secondsLeft } from '../lib/idle';

describe('idle phases', () => {
  it('is active, then warns 2 minutes before the limit, then expires', () => {
    expect(idlePhase(1000, 1000)).toBe('active');
    expect(idlePhase(IDLE_LIMIT_MS - WARN_BEFORE_MS - 1, 0)).toBe('active');
    expect(idlePhase(IDLE_LIMIT_MS - WARN_BEFORE_MS, 0)).toBe('warning');
    expect(idlePhase(IDLE_LIMIT_MS, 0)).toBe('expired');
    expect(secondsLeft(IDLE_LIMIT_MS - 90_000, 0)).toBe(90);
  });
});

describe('IdleWarning', () => {
  const assign = vi.fn();
  beforeEach(() => {
    vi.useFakeTimers();
    localStorage.clear();
    localStorage.setItem('token', 't');
    Object.defineProperty(window, 'location', { value: { set href(v: string) { assign(v); } }, writable: true });
  });
  afterEach(() => { vi.useRealTimers(); assign.mockReset(); });

  it('warns before the limit and "Stay signed in" resets the clock', () => {
    render(<IdleWarning />);
    act(() => { vi.advanceTimersByTime(IDLE_LIMIT_MS - WARN_BEFORE_MS + 1000); });
    expect(screen.getByRole('alertdialog', { name: 'Are you still there?' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Stay signed in' }));
    act(() => { vi.advanceTimersByTime(1000); });
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(localStorage.getItem('token')).toBe('t');
  });

  it('signs out at the limit: sign-in data cleared, back to sign-in', () => {
    render(<IdleWarning />);
    act(() => { vi.advanceTimersByTime(IDLE_LIMIT_MS + 1000); });
    expect(localStorage.getItem('token')).toBeNull();
    expect(assign).toHaveBeenCalledWith('/');
  });

  it('activity in another tab (the shared timestamp) keeps this tab signed in', () => {
    render(<IdleWarning />);
    act(() => { vi.advanceTimersByTime(IDLE_LIMIT_MS - 60_000); });
    localStorage.setItem(LAST_ACTIVITY_KEY, String(Date.now()));
    act(() => { vi.advanceTimersByTime(120_000); });
    expect(localStorage.getItem('token')).toBe('t');
    expect(assign).not.toHaveBeenCalled();
  });
});
