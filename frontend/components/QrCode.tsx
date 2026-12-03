'use client';
import { useMemo } from 'react';
import QRCode from 'qrcode';

// A QR code drawn in the browser from `value` (the qrcode package builds the module grid; nothing is fetched or sent,
// which matters because the otpauth link carries the two-factor secret). Black on white in both themes, since
// phone cameras read dark modules on a light ground, with the 4-module quiet zone the QR standard asks for.
// One SVG path: each row's dark runs as `M<x> <y>h<n>v1h-<n>z`.
const QUIET = 4;

export function qrPath(value: string): { size: number; d: string } {
  const { modules } = QRCode.create(value, { errorCorrectionLevel: 'M' });
  const n = modules.size;
  let d = '';
  for (let y = 0; y < n; y++) {
    let x = 0;
    while (x < n) {
      if (!modules.get(y, x)) { x++; continue; }
      const start = x;
      while (x < n && modules.get(y, x)) x++;
      d += `M${start + QUIET} ${y + QUIET}h${x - start}v1h-${x - start}z`;
    }
  }
  return { size: n + 2 * QUIET, d };
}

export function QrCode({ value, label, size = 208 }: { value: string; label: string; size?: number }) {
  const { size: cells, d } = useMemo(() => qrPath(value), [value]);
  return (
    <svg className="pc-qr" role="img" aria-label={label} viewBox={`0 0 ${cells} ${cells}`}
      width={size} height={size} shapeRendering="crispEdges" xmlns="http://www.w3.org/2000/svg">
      <rect width={cells} height={cells} fill="#ffffff" />
      <path d={d} fill="#000000" />
    </svg>
  );
}
