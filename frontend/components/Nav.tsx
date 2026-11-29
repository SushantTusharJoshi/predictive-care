'use client';
import { useState, useEffect, type KeyboardEvent, type MouseEvent } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { logout } from '../lib/api';
import { homeFor, navItems, roleLabel, type Me } from '../lib/roles';
import { loadMe } from '../lib/session';
import { Badge, Button, Icon, ThemeToggle } from './ui';

// Items come from GET /auth/me (role and permissions), so each role sees only what it may use.
// Under 768 px the links, account and theme toggle fold into a menu opened by the Menu button.
export default function Nav() {
  const path = usePathname();
  const [me, setMe] = useState<Me | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!localStorage.getItem('token')) return;
    loadMe().then(setMe).catch(() => setMe(null));
  }, []);

  const links = navItems(me);

  // Moves focus to the page's <main>, whichever screen renders it.
  function skipToMain(e: MouseEvent<HTMLAnchorElement>) {
    const main = document.querySelector('main');
    if (!main) return;
    e.preventDefault();
    if (!main.hasAttribute('tabindex')) main.setAttribute('tabindex', '-1');
    main.focus();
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
              {me && (
                <>
                  <span className="ui-nav__name">{me.name}</span>
                  <Badge data-testid="header-role">{roleLabel(me.role)}</Badge>
                </>
              )}
              <ThemeToggle compact />
              {me && <Button variant="secondary" icon="log-out" onClick={logout}>Log out</Button>}
            </div>
          </div>
        </nav>
      </header>
    </>
  );
}
