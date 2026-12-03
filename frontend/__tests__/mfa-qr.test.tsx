import { beforeEach, describe, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import jsQR from 'jsqr';
import TwoFactorPage from '../app/account/two-factor/page';
import { QrCode } from '../components/QrCode';
import { apiBase } from '../lib/api';
import { resetMe } from '../lib/session';
import { expectNoAxeViolations } from './helpers/axe';
import { meFor, signIn, stubFetch } from './helpers/portal';

// The enrolment QR code (components/QrCode.tsx): drawn in the browser from otpauth_uri, decoded here by an
// independent reader (jsQR) to prove it carries exactly that text, with the setup key and the link kept below it.

const URI = 'otpauth://totp/PredictiveCare:dr.kim%40clinic.example?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP'
  + '&issuer=PredictiveCare&algorithm=SHA1&digits=6&period=30';

// Rasterise the SVG (one path of `M<x> <y>h<n>v1h-<n>z` runs on a white rect) at 4 pixels per module, then decode it.
function decode(svg: SVGSVGElement): string | null {
  const cells = Number(svg.getAttribute('viewBox')!.split(' ')[2]);
  const scale = 4;
  const w = cells * scale;
  const px = new Uint8ClampedArray(w * w * 4).fill(255);
  const d = svg.querySelector('path')!.getAttribute('d')!;
  const runs = [...d.matchAll(/M(\d+) (\d+)h(\d+)v1h-(\d+)z/g)];
  expect(runs.map(r => r[0]).join('')).toBe(d); // nothing in the path the rasteriser skipped
  for (const [, xs, ys, ns] of runs) {
    const x0 = Number(xs), y0 = Number(ys), n = Number(ns);
    for (let y = y0 * scale; y < (y0 + 1) * scale; y++) {
      for (let x = x0 * scale; x < (x0 + n) * scale; x++) {
        const i = (y * w + x) * 4;
        px[i] = px[i + 1] = px[i + 2] = 0;
      }
    }
  }
  return jsQR(px, w, w)?.data ?? null;
}

beforeEach(() => resetMe());

describe('QR code', () => {
  it('encodes exactly the text it is given', () => {
    render(<QrCode value={URI} label="QR code" />);
    expect(decode(screen.getByRole('img', { name: 'QR code' }) as unknown as SVGSVGElement)).toBe(URI);
  });

  it('is black on white in both themes and fits a narrow screen', () => {
    render(<QrCode value={URI} label="QR code" />);
    const svg = screen.getByRole('img', { name: 'QR code' });
    expect(svg.querySelector('rect')!.getAttribute('fill')).toBe('#ffffff');
    expect(svg.querySelector('path')!.getAttribute('fill')).toBe('#000000');
    expect(svg.getAttribute('class')).toBe('pc-qr'); // max-width: 100%, height: auto (app/globals.css)
  });
});

describe('enrolment page', () => {
  it('shows the QR code of otpauth_uri above the setup key and the link, and sends the secret nowhere else', async () => {
    signIn('physician');
    const fetchMock = stubFetch({
      '/auth/mfa/status': { applies: true, enrolled: false, pending: false, key_configured: true },
      '/auth/mfa/enroll/start': { secret: 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP', enrolment_id: 'e-1', otpauth_uri: URI },
      '/auth/me': { ...meFor('physician', 'dr.kim@clinic.example'), demo: false },
    });
    const { container } = render(<TwoFactorPage />);
    fireEvent.change(await screen.findByLabelText(/Your password/), { target: { value: 'a long password' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set up two-factor sign-in' }));

    const qr = await screen.findByRole('img', { name: 'QR code to add PredictiveCare to your authenticator app' });
    expect(decode(qr as unknown as SVGSVGElement)).toBe(URI);
    const key = screen.getByTestId('mfa-secret');
    const link = screen.getByRole('link', { name: 'Open in authenticator app' });
    expect(link.getAttribute('href')).toBe(URI);
    expect(qr.compareDocumentPosition(key) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(key.compareDocumentPosition(link) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // drawn locally: no image URL, and every request went to our own API
    expect(container.querySelector('img')).toBeNull();
    expect(fetchMock.mock.calls.every(([input]) => String(input).startsWith(apiBase()))).toBe(true);
    await expectNoAxeViolations(container);
  });
});
