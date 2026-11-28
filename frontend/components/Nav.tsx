'use client';
import { useState, useEffect } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { logout } from '../lib/api';
import { homeFor, navItems, roleLabel, type Me } from '../lib/roles';
import { loadMe } from '../lib/session';

// Items come from GET /auth/me (role and permissions), so each role sees only what it may use.
export default function Nav() {
  const path = usePathname();
  const [me, setMe] = useState<Me | null>(null);

  useEffect(() => {
    if (!localStorage.getItem('token')) return;
    loadMe().then(setMe).catch(() => setMe(null));
  }, []);

  const links = navItems(me);

  return (
    <nav aria-label="Main" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                  flexWrap: 'wrap', gap: 12,
                  padding: '12px 24px', background: 'var(--bg2)', borderBottom: '1px solid var(--border)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 24, flexWrap: 'wrap' }}>
        <Link href={me ? homeFor(me.role) : '/'} style={{ fontSize: 18, fontWeight: 700, textDecoration: 'none', color: 'var(--tx1)' }}>
          <span style={{ color: 'var(--accent)' }}>Predictive</span>Care
        </Link>
        {links.map(l => (
          <Link key={l.href} href={l.href}
            className={`nav-link ${path === l.href ? 'active' : ''}`}>
            {l.label}
          </Link>
        ))}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        {me && (
          <>
            <span style={{ fontSize: 13, color: 'var(--tx3)' }}>{me.name}</span>
            <span data-testid="header-role" className="badge badge-low" style={{ fontSize: 12 }}>
              {roleLabel(me.role)}
            </span>
            <button className="btn btn-secondary" style={{ fontSize: 12, padding: '4px 12px' }} onClick={logout}>
              Logout
            </button>
          </>
        )}
      </div>
    </nav>
  );
}
