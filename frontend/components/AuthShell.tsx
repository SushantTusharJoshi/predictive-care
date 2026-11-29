'use client';
import type { ReactNode } from 'react';
import { Card, ThemeToggle } from './ui';

// The frame of the pages people use before they are signed in (sign in, sign-up, password reset, staff
// invitation): the theme switch, then one card with the brand, the page's one h1, an optional line of context,
// the page body, an optional note and links. Each route names its browser tab with metadata in its layout.
export function AuthShell({ title, lead, note, links, children }:
  { title: string; lead?: ReactNode; note?: ReactNode; links?: ReactNode; children: ReactNode }) {
  return (
    <main id="main" tabIndex={-1} className="ui-auth">
      <div className="ui-auth__top"><ThemeToggle /></div>
      <Card as="div" padding="lg" className="ui-auth__card">
        <p className="ui-auth__brand"><span className="ui-brand-accent">Predictive</span>Care</p>
        <h1 className="ui-auth__title">{title}</h1>
        {lead && <p className="ui-auth__lead">{lead}</p>}
        <div className="ui-auth__body">{children}</div>
        {note && <p className="ui-auth__note">{note}</p>}
        {links && <div className="ui-auth__links">{links}</div>}
      </Card>
    </main>
  );
}
