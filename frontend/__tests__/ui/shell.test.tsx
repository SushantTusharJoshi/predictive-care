import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import Nav from '../../components/Nav';
import { PageContainer } from '../../components/ui';
import { resetMe } from '../../lib/session';
import { meFor, signIn, stubFetch } from '../helpers/portal';
import { expectNoAxeViolations } from '../helpers/axe';

// The app shell: skip link, the main nav with its phone menu, and the page container.

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/portal/care-team',
  useSearchParams: () => new URLSearchParams(),
}));

beforeEach(() => resetMe());

async function renderShell() {
  signIn('nurse');
  stubFetch({ '/auth/me': meFor('nurse', 'rn.williams') });
  const utils = render(<><Nav /><PageContainer><h1>My patients</h1></PageContainer></>);
  await waitFor(() => expect(screen.getByTestId('header-role')).toBeTruthy());
  return utils;
}

describe('app shell', () => {
  it('has no axe violations when signed in', async () => {
    const { container } = await renderShell();
    await expectNoAxeViolations(container);
  });

  it('marks the current page in the nav', async () => {
    await renderShell();
    const nav = screen.getByRole('navigation', { name: 'Main' });
    expect(within(nav).getByRole('link', { name: 'My patients' }).getAttribute('aria-current')).toBe('page');
    expect(within(nav).getByRole('link', { name: 'Alerts' }).getAttribute('aria-current')).toBeNull();
  });

  it('opens and closes the phone menu, and Escape closes it with focus back on the button', async () => {
    await renderShell();
    const button = screen.getByRole('button', { name: 'Menu' });
    expect(button.getAttribute('aria-expanded')).toBe('false');
    expect(document.getElementById(button.getAttribute('aria-controls')!)).toBeTruthy();

    fireEvent.click(button);
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByRole('navigation').getAttribute('data-open')).toBe('true');

    const link = screen.getByRole('link', { name: 'Alerts' });
    link.focus();
    fireEvent.keyDown(link, { key: 'Escape' });
    expect(button.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(button);
  });

  it('closes the phone menu when a link is chosen', async () => {
    await renderShell();
    fireEvent.click(screen.getByRole('button', { name: 'Menu' }));
    fireEvent.click(screen.getByRole('link', { name: 'Alerts' }));
    expect(screen.getByRole('button', { name: 'Menu' }).getAttribute('aria-expanded')).toBe('false');
  });

  it('the skip link moves focus to <main>', async () => {
    await renderShell();
    fireEvent.click(screen.getByRole('link', { name: 'Skip to main content' }));
    expect(document.activeElement).toBe(screen.getByRole('main'));
  });

  it('keeps the theme toggle and log out in the nav', async () => {
    await renderShell();
    const nav = screen.getByRole('navigation', { name: 'Main' });
    expect(within(nav).getByRole('button', { name: 'Dark theme' })).toBeTruthy();
    expect(within(nav).getByRole('button', { name: 'Log out' })).toBeTruthy();
  });
});
