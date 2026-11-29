// Checks that run inside the page. Each function is self-contained because Playwright serializes it into
// the browser; nothing outside the function body is available there.

// Cumulative layout shift as Chrome defines it: the largest session window of layout-shift entries
// (gaps under 1 s, windows up to 5 s), ignoring shifts right after user input. Installed before load.
export function installClsObserver() {
  const w = window as any;
  w.__cls = 0;
  let session = 0;
  let first = 0;
  let last = 0;
  new PerformanceObserver(list => {
    for (const e of list.getEntries() as any[]) {
      if (e.hadRecentInput) continue;
      if (session && e.startTime - last < 1000 && e.startTime - first < 5000) {
        session += e.value;
      } else {
        session = e.value;
        first = e.startTime;
      }
      last = e.startTime;
      if (session > w.__cls) w.__cls = session;
    }
  }).observe({ type: 'layout-shift', buffered: true });
}

export type AxeViolation = { id: string; impact: string | null; nodes: number; help: string };

export type DomMetrics = {
  cls: number;
  overflowPx: number;
  overflowing: string[];
  minFontPx: number | null;
  minFontSample: string;
  textElements: number;
  contrastFailures: number;
  contrastUnknown: number;
  contrastSamples: { text: string; ratio: number; fg: string; bg: string; px: number }[];
  tapTargets: number;
  tapUnder44: number;
  tapUnder24: number;
  tapSamples: { el: string; w: number; h: number }[];
};

export function measureDom(): DomMetrics {
  type RGBA = [number, number, number, number];

  const describe = (el: Element) => {
    const id = el.id ? `#${el.id}` : '';
    const cls = typeof (el as HTMLElement).className === 'string' && (el as HTMLElement).className.trim()
      ? `.${(el as HTMLElement).className.trim().split(/\s+/).slice(0, 2).join('.')}` : '';
    const text = (el.textContent || (el as HTMLInputElement).placeholder || el.getAttribute('aria-label') || '').trim().slice(0, 40);
    return `${el.tagName.toLowerCase()}${id}${cls}${text ? ` "${text}"` : ''}`;
  };

  const parse = (c: string): RGBA | null => {
    const m = c.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(/[\s,/]+/).filter(Boolean).map(Number);
    return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1];
  };
  const over = (top: RGBA, under: RGBA): RGBA => {
    const a = top[3];
    return [top[0] * a + under[0] * (1 - a), top[1] * a + under[1] * (1 - a), top[2] * a + under[2] * (1 - a), 1];
  };
  const lum = (c: RGBA) => {
    const ch = c.slice(0, 3).map(v => {
      const s = v / 255;
      return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
  };
  const ratio = (a: RGBA, b: RGBA) => {
    const [l1, l2] = [lum(a), lum(b)].sort((x, y) => y - x);
    return (l1 + 0.05) / (l2 + 0.05);
  };

  const visible = (el: Element) => {
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) return false; // also skips .sr-only text
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && Number(s.opacity) > 0;
  };

  // background behind an element: composite ancestor background colors up to the canvas (white).
  // An ancestor with a background image or gradient makes the result unknown.
  const backgroundOf = (el: Element): RGBA | null => {
    const layers: RGBA[] = [];
    for (let n: Element | null = el; n; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (s.backgroundImage && s.backgroundImage !== 'none') return null;
      const c = parse(s.backgroundColor);
      if (c && c[3] > 0) {
        layers.push(c);
        if (c[3] >= 1) break;
      }
    }
    let bg: RGBA = [255, 255, 255, 1];
    for (let i = layers.length - 1; i >= 0; i--) bg = over(layers[i], bg);
    return bg;
  };
  const opacityOf = (el: Element) => {
    let o = 1;
    for (let n: Element | null = el; n; n = n.parentElement) o *= Number(getComputedStyle(n).opacity);
    return o;
  };

  // elements that own visible text directly
  const textEls: Element[] = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set<Element>();
  for (let t = walker.nextNode(); t; t = walker.nextNode()) {
    const el = t.parentElement;
    if (!el || seen.has(el) || !(t.textContent || '').trim()) continue;
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'TITLE'].includes(el.tagName)) continue;
    seen.add(el);
    if (visible(el)) textEls.push(el);
  }
  // form fields show their value or placeholder as text too
  document.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=file]), select, textarea')
    .forEach(el => { if (!seen.has(el) && visible(el)) textEls.push(el); });

  let minFontPx: number | null = null;
  let minFontSample = '';
  let contrastFailures = 0;
  let contrastUnknown = 0;
  const contrastSamples: DomMetrics['contrastSamples'] = [];
  for (const el of textEls) {
    const s = getComputedStyle(el);
    const px = parseFloat(s.fontSize);
    if (minFontPx === null || px < minFontPx) { minFontPx = px; minFontSample = describe(el); }
    if (el.closest('[disabled], [aria-disabled="true"]')) continue; // WCAG exempts disabled controls
    const isSvg = el instanceof SVGElement;
    const fg0 = parse(isSvg && s.fill && s.fill !== 'none' ? s.fill : s.color);
    const bg = backgroundOf(el);
    if (!fg0 || !bg) { contrastUnknown++; continue; }
    const fg = over([fg0[0], fg0[1], fg0[2], fg0[3] * opacityOf(el)], bg);
    const r = ratio(fg, bg);
    const large = px >= 24 || (px >= 18.66 && Number(s.fontWeight) >= 700);
    if (r < (large ? 3 : 4.5)) {
      contrastFailures++;
      if (contrastSamples.length < 15) {
        contrastSamples.push({ text: describe(el), ratio: Math.round(r * 100) / 100,
          fg: `rgb(${fg.slice(0, 3).map(Math.round).join(',')})`, bg: `rgb(${bg.slice(0, 3).map(Math.round).join(',')})`, px });
      }
    }
  }

  // tap targets: everything a finger can activate
  const tapSel = 'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=link], '
    + '[role=tab], [role=checkbox], [role=menuitem], [onclick], [tabindex]:not([tabindex="-1"])';
  let tapTargets = 0;
  let tapUnder44 = 0;
  let tapUnder24 = 0;
  const tapSamples: DomMetrics['tapSamples'] = [];
  document.querySelectorAll(tapSel).forEach(el => {
    if (!visible(el)) return;
    tapTargets++;
    const r = el.getBoundingClientRect();
    if (r.width < 44 || r.height < 44) {
      tapUnder44++;
      if (tapSamples.length < 15) tapSamples.push({ el: describe(el), w: Math.round(r.width), h: Math.round(r.height) });
    }
    if (r.width < 24 || r.height < 24) tapUnder24++;
  });

  // horizontal overflow: page wider than the viewport, and the elements that stick out
  const vw = document.documentElement.clientWidth;
  const overflowPx = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - vw;
  const overflowing: string[] = [];
  if (overflowPx > 0) {
    document.querySelectorAll('body *').forEach(el => {
      if (overflowing.length >= 10) return;
      const r = el.getBoundingClientRect();
      if (r.right > vw + 1 && r.width > 0 && !(el.parentElement && el.parentElement.getBoundingClientRect().right > vw + 1)) {
        overflowing.push(`${describe(el)} (right edge ${Math.round(r.right)}px)`);
      }
    });
  }

  return {
    cls: Math.round(((window as any).__cls || 0) * 10000) / 10000,
    overflowPx: Math.max(0, overflowPx), overflowing,
    minFontPx, minFontSample, textElements: textEls.length,
    contrastFailures, contrastUnknown, contrastSamples,
    tapTargets, tapUnder44, tapUnder24, tapSamples,
  };
}
