'use client';
import IdleWarning from './IdleWarning';
import { useState, useEffect, useLayoutEffect, type KeyboardEvent, type MouseEvent } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { logout } from '../lib/api';
import { homeFor, navItems, roleLabel, type Me } from '../lib/roles';
import { loadMe } from '../lib/session';
import { Badge, Button, Icon, ThemeToggle } from './ui';

// useLayoutEffect warns during server rendering; the shell only needs it in the browser.
const useBrowserLayoutEffect = typeof window === 'undefined' ? useEffect : useLayoutEffect;

type Who = { name: string; role: string; deidentified: boolean };

// Runs in <head> before first paint (app/layout.tsx): marks <html> for the de-identified role from what sign-in
// stored, so the banner below is laid out from the first frame and nothing moves when the page hydrates. Display
// only; GET /auth/me then sets or clears the mark from the server's answer.
export const DEID_ATTR = 'data-deidentified';
export const DEID_INIT_SCRIPT = `try{if(localStorage.getItem('token')&&localStorage.getItem('role')==='admin')document.documentElement.setAttribute('${DEID_ATTR}','')}catch(e){}`;

// Items come from GET /auth/me (role and permissions), so each role sees only what it may use.
// Under 1024 px the links, theme toggle and log out fold into a menu opened by the Menu button; the role
// indicator (who is signed in, in which role) stays visible at every width. The de-identified role (admin)
// gets a persistent banner under the bar on every page.
export default function Nav() {
  const path = usePathname();
  const [me, setMe] = useState<Me | null>(null);
  const [hint, setHint] = useState<Who | null>(null);
  const [open, setOpen] = useState(false);

  // Until GET /auth/me answers, show what sign-in stored, so the header does not jump when it arrives.
  useBrowserLayoutEffect(() => {
    if (!localStorage.getItem('token')) return;
    const role = localStorage.getItem('role') || '';
    if (role) setHint({ name: localStorage.getItem('name') || '', role, deidentified: role === 'admin' });
  }, []);

  useEffect(() => {
    if (!localStorage.getItem('token')) return;
    loadMe().then(setMe).catch(() => setMe(null));
  }, []);

  const links = navItems(me);
  const who: Who | null = me ? { name: me.name, role: me.role, deidentified: !!me.visibility?.deidentified } : hint;

  const deidentified = who ? who.deidentified : null;
  useEffect(() => {
    if (deidentified !== null) document.documentElement.toggleAttribute(DEID_ATTR, deidentified);
  }, [deidentified]);

  // Moves focus to the page's <main>, whichever screen renders it, or to its h1 on a screen without one.
  function skipToMain(e: MouseEvent<HTMLAnchorElement>) {
    const main = document.querySelector('main') || document.querySelector('h1');
    if (!main) return;
    e.preventDefault();
    if (!main.hasAttribute('tabindex')) main.setAttribute('tabindex', '-1');
    (main as HTMLElement).focus();
  }

  function onKeyDown(e: KeyboardEvent<HTMLElement>) {
    if (e.key === 'Escape' && open) {
      setOpen(false);
      document.getElementById('nav-menu-button')?.focus();
    }
  }

  return (
    <>
      <a href="#main" className="ui-skip-link" onClick={skipToMain}>Skip to main content</a>
      {hint && <IdleWarning />}
      <header className="ui-shell-header">
        <nav aria-label="Main" className="ui-nav" data-open={open} onKeyDown={onKeyDown}>
          <div className="ui-nav__bar">
            <Link href={me ? homeFor(me.role) : '/'} className="ui-nav__brand">
              <span className="ui-brand-accent">Predictive</span>Care
            </Link>
            <button id="nav-menu-button" type="button" className="ui-button ui-button--ghost ui-nav__menu-button"
              aria-expanded={open} aria-controls="nav-menu" onClick={() => setOpen(o => !o)}>
              <Icon name={open ? 'x' : 'menu'} size={22} />
              <span>Menu</span>
            </button>
          </div>
          {/* always rendered, so its height is kept before the browser knows who is signed in */}
          <p className="ui-nav__who" data-testid="role-indicator">
            {who && (
              <>
                <span className="sr-only">Signed in as </span>
                {who.name && <span className="ui-nav__name">{who.name}</span>}
                <Badge data-testid="header-role">{roleLabel(who.role)}</Badge>
              </>
            )}
          </p>
          <div id="nav-menu" className="ui-nav__menu">
            <ul className="ui-nav__links">
              {links.map(l => (
                <li key={l.href}>
                  <Link href={l.href} className="ui-nav__link" aria-current={path === l.href ? 'page' : undefined}
                    onClick={() => setOpen(false)}>
                    {l.label}
                  </Link>
                </li>
              ))}
            </ul>
            <div className="ui-nav__user">
              <ThemeToggle compact />
              {who && <Button variant="secondary" icon="log-out" onClick={logout}>Log out</Button>}
            </div>
          </div>
        </nav>
        {/* always in the HTML, shown by CSS only while <html> carries the de-identified mark */}
        <div className="ui-deid-banner" data-testid="deidentified-banner">
          <div className="ui-deid-banner__inner">
            <Icon name="eye" size={20} />
            <p>
              <span className="ui-deid-banner__title">De-identified view.</span>{' '}
              Patients appear by MRN only; names, dates of birth and contact details are hidden.
            </p>
          </div>
        </div>
      </header>
    </>
  );
}
