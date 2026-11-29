// Security headers on every page. The JWT sits in localStorage, so the Content-Security-Policy limits where
// scripts may come from and where the page may send data (the API in NEXT_PUBLIC_API_BASE only), and
// frame-ancestors 'none' with X-Frame-Options: DENY stops other sites from framing the pages (clickjacking).
// Next.js inlines its own bootstrap scripts and React sets inline styles, hence 'unsafe-inline' for both;
// 'unsafe-eval' is added in development only, where React Refresh needs it.
const apiOrigin = (() => {
  try {
    return new URL(process.env.NEXT_PUBLIC_API_BASE || 'http://localhost:8000').origin;
  } catch {
    return '';
  }
})();

function contentSecurityPolicy(dev = process.env.NODE_ENV !== 'production') {
  return [
    "default-src 'self'",
    `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ''}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    `connect-src 'self' ${apiOrigin}${dev ? ' ws:' : ''}`.trim(),
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
  ].join('; ');
}

const securityHeaders = [
  { key: 'Content-Security-Policy', value: contentSecurityPolicy() },
  { key: 'X-Frame-Options', value: 'DENY' },
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  // sign-up, invite and reset pages carry a token in the address; it must not leave in a Referer header
  { key: 'Referrer-Policy', value: 'no-referrer' },
  { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=()' },
];

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: 'standalone',
  eslint: { ignoreDuringBuilds: true },
  typescript: { ignoreBuildErrors: true },
  async headers() {
    return [{ source: '/:path*', headers: securityHeaders }];
  },
};

module.exports = nextConfig;
