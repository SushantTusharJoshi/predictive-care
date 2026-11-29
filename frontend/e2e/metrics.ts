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

// ---- Rule checks C1 to C18 (docs/ui/rules.md). They report; none of them fails the run yet. ----

export type CheckArgs = { actions: { label: string; pattern: string }[]; roleLabel: string | null; userName: string | null; admin: boolean };

export type PageChecks = {
  domText: string;
  title: string;
  c3: string[];
  c4: string[];
  c5: string[];
  c7: { count: number; samples: string[] };
  c10: string[];
  c11: { colors: string[]; elements: number; tokens: number };
  c13: { tables: number; issues: string[] };
  c14: { h1: number; skipped: string[]; lang: string; title: string };
  c16: { alerts: number; samples: string[] };
  c18: string[];
};

// Static checks on the loaded page. The caller turns the raw findings into counts.
export function measureChecks(args: CheckArgs): PageChecks {
  const describe = (el: Element) => {
    const id = el.id ? `#${el.id}` : '';
    const cls = typeof (el as HTMLElement).className === 'string' && (el as HTMLElement).className.trim()
      ? `.${(el as HTMLElement).className.trim().split(/\s+/).slice(0, 2).join('.')}` : '';
    const text = (el.textContent || (el as HTMLInputElement).placeholder || el.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 40);
    return `${el.tagName.toLowerCase()}${id}${cls}${text ? ` "${text}"` : ''}`;
  };
  const visible = (el: Element) => {
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && Number(s.opacity) > 0;
  };
  const name = (el: Element) => {
    const label = el.getAttribute('aria-label');
    if (label) return label.trim();
    const by = el.getAttribute('aria-labelledby');
    if (by) return by.split(/\s+/).map(id => document.getElementById(id)?.textContent || '').join(' ').trim();
    return ((el as HTMLInputElement).value && el.tagName === 'INPUT' ? (el as HTMLInputElement).value : el.textContent || '').trim();
  };
  const controls = 'button, a[href], [role=button], [role=link], input[type=submit], input[type=button]';
  const all = Array.from(document.querySelectorAll('body *'));

  // C2 input: all text in the DOM, hidden or not, plus attribute values (scripts and styles left out)
  const clone = document.body.cloneNode(true) as HTMLElement;
  clone.querySelectorAll('script, style, noscript').forEach(n => n.remove());
  const attrs = Array.from(clone.querySelectorAll('*')).flatMap(el => Array.from(el.attributes)
    .filter(a => !['class', 'style', 'd', 'viewBox', 'points', 'transform'].includes(a.name)).map(a => a.value));
  const domText = `${clone.textContent || ''}\n${attrs.join('\n')}`;

  // C3: forbidden action controls present (disabled ones count too)
  const c3: string[] = [];
  document.querySelectorAll(controls).forEach(el => {
    const n = name(el).replace(/\s+/g, ' ');
    for (const a of args.actions) if (new RegExp(a.pattern, 'i').test(n)) c3.push(`${a.label}: ${describe(el)}`);
  });

  // C4: disabled controls with no reason (aria-describedby to text, or text right after the control)
  const c4: string[] = [];
  document.querySelectorAll('button, input, select, textarea, [aria-disabled="true"]').forEach(el => {
    const disabled = (el as HTMLButtonElement).disabled || el.getAttribute('aria-disabled') === 'true';
    if (!disabled || !visible(el) || (el as HTMLInputElement).type === 'hidden') return;
    const by = (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean)
      .map(id => document.getElementById(id)?.textContent || '').join('').trim();
    const next = el.nextElementSibling;
    const after = next && !next.matches(controls) ? (next.textContent || '').trim() : '';
    if (!by && !after) c4.push(describe(el));
  });

  // C5: role and user in the header; admin pages also say "De-identified view"
  const c5: string[] = [];
  if (args.roleLabel) {
    const header = document.querySelector('header, [role=banner]');
    const ht = header ? (header as HTMLElement).innerText : '';
    if (!header) c5.push('no header');
    else {
      if (!ht.includes(args.roleLabel)) c5.push(`role "${args.roleLabel}" not in header`);
      if (args.userName && !ht.includes(args.userName)) c5.push(`user "${args.userName}" not in header`);
    }
    if (args.admin && !/de-identified view/i.test(document.body.innerText)) c5.push('no "De-identified view" banner');
  }

  // C7: targets under 44 x 44, leaving out links inside running text
  let c7count = 0;
  const c7samples: string[] = [];
  const tapSel = 'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=link], '
    + '[role=tab], [role=checkbox], [role=menuitem], [onclick], [tabindex]:not([tabindex="-1"])';
  document.querySelectorAll(tapSel).forEach(el => {
    if (!visible(el)) return;
    if (el.tagName === 'A' && getComputedStyle(el).display === 'inline') {
      const own = (el.textContent || '').trim().length;
      const around = (el.parentElement?.textContent || '').trim().length;
      if (around > own) return;
    }
    const r = el.getBoundingClientRect();
    if (r.width < 44 || r.height < 44) {
      c7count++;
      if (c7samples.length < 10) c7samples.push(`${describe(el)} ${Math.round(r.width)}x${Math.round(r.height)}`);
    }
  });

  // loaders may keep moving (C9, C10)
  const loader = (el: Element) => !!el.closest('[role=progressbar], [class*="spin"], [class*="loader"]');
  const secs = (v: string) => Math.max(0, ...v.split(',').map(s => s.trim().endsWith('ms') ? parseFloat(s) / 1000 : parseFloat(s) || 0));

  // C10: style tells
  const c10: string[] = [];
  for (const el of all) {
    const s = getComputedStyle(el);
    if (s.transitionProperty.split(',').map(p => p.trim()).includes('all') && secs(s.transitionDuration) > 0) c10.push(`transition: all on ${describe(el)}`);
    if (s.backgroundClip === 'text' || (s as any).webkitBackgroundClip === 'text') c10.push(`background-clip: text on ${describe(el)}`);
    if (s.backdropFilter && s.backdropFilter !== 'none') c10.push(`backdrop-filter on ${describe(el)}`);
    if (s.animationName !== 'none' && s.animationIterationCount.includes('infinite') && !loader(el)) c10.push(`infinite animation ${s.animationName} on ${describe(el)}`);
  }

  // C11: computed colors not in the token set (every --color-* custom property on :root, in the current theme)
  const tokenNames = new Set<string>();
  for (const sheet of Array.from(document.styleSheets)) {
    let rules: CSSRuleList;
    try { rules = sheet.cssRules; } catch { continue; }
    const visit = (list: CSSRuleList) => {
      for (const r of Array.from(list)) {
        if ((r as CSSStyleRule).style) {
          const st = (r as CSSStyleRule).style;
          for (let i = 0; i < st.length; i++) if (st[i].startsWith('--color-')) tokenNames.add(st[i]);
        }
        if ((r as CSSGroupingRule).cssRules) visit((r as CSSGroupingRule).cssRules);
      }
    };
    visit(rules);
  }
  const probe = document.createElement('span');
  document.body.appendChild(probe);
  const rgb = (c: string) => {
    const m = c.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(/[\s,/]+/).filter(Boolean).map(Number);
    if (p.length > 3 && p[3] === 0) return null; // transparent
    return `rgb(${p[0]}, ${p[1]}, ${p[2]})`;
  };
  const tokens = new Set<string>();
  tokenNames.forEach(t => {
    probe.style.color = `var(${t})`;
    const v = rgb(getComputedStyle(probe).color);
    if (v) tokens.add(v);
  });
  probe.remove();
  const off = new Map<string, number>();
  let offElements = 0;
  for (const el of all) {
    if (!visible(el)) continue;
    const s = getComputedStyle(el);
    const used: string[] = [];
    if ((el.textContent || '').trim() && !(el instanceof SVGElement)) used.push(s.color);
    used.push(s.backgroundColor);
    for (const side of ['Top', 'Right', 'Bottom', 'Left']) {
      if (parseFloat((s as any)[`border${side}Width`]) > 0 && (s as any)[`border${side}Style`] !== 'none') used.push((s as any)[`border${side}Color`]);
    }
    // only SVG shapes and text paint; containers like <g> just pass fill down
    if (el instanceof SVGElement && /^(path|rect|circle|ellipse|line|polyline|polygon|text|tspan)$/.test(el.tagName)) {
      if (s.fill && s.fill !== 'none') used.push(s.fill);
      if (s.stroke && s.stroke !== 'none') used.push(s.stroke);
    }
    let bad = false;
    for (const c of used) {
      const v = rgb(c);
      if (v && !tokens.has(v)) { off.set(v, (off.get(v) || 0) + 1); bad = true; }
    }
    if (bad) offElements++;
  }

  // C13: tables
  const tables = Array.from(document.querySelectorAll('table')).filter(visible);
  const c13: string[] = [];
  tables.forEach((t, i) => {
    const label = `table ${i + 1}`;
    if (!t.querySelector('caption') || !(t.querySelector('caption')!.textContent || '').trim()) c13.push(`${label}: no caption`);
    const noScope = Array.from(t.querySelectorAll('th')).filter(th => !th.getAttribute('scope')).length;
    if (noScope) c13.push(`${label}: ${noScope} th without scope`);
    const bodyRows = Array.from(t.querySelectorAll('tbody tr'));
    const noRowHead = bodyRows.filter(tr => tr.firstElementChild && tr.firstElementChild.tagName !== 'TH').length;
    if (noRowHead) c13.push(`${label}: ${noRowHead} rows whose first cell is not a th`);
    const leftNums = Array.from(t.querySelectorAll('td')).filter(td => /^[-+]?[\d,.]+\s*%?$/.test((td.textContent || '').trim())
      && !['right', 'end'].includes(getComputedStyle(td).textAlign)).length;
    if (leftNums) c13.push(`${label}: ${leftNums} numeric cells not right-aligned`);
  });

  // C14: headings, lang, title
  const heads = Array.from(document.querySelectorAll('h1, h2, h3, h4, h5, h6')).filter(visible);
  const skipped: string[] = [];
  let prev = 0;
  for (const h of heads) {
    const lvl = Number(h.tagName[1]);
    if (prev && lvl > prev + 1) skipped.push(`h${prev} to ${describe(h)}`);
    prev = lvl;
  }

  // C16: alert banners on screen (role=alert or the Alert component), outermost only
  const alerts = Array.from(document.querySelectorAll('[role=alert], .ui-alert'))
    .filter(el => visible(el) && !el.parentElement?.closest('[role=alert], .ui-alert'));

  // C18: emoji in nav and controls; fields labelled only by a placeholder
  const c18: string[] = [];
  const emoji = /\p{Extended_Pictographic}/u;
  document.querySelectorAll('nav, button, [role=button], a.ui-button').forEach(el => {
    if (visible(el) && emoji.test(el.textContent || '') && !el.parentElement?.closest('nav')) c18.push(`emoji in ${describe(el)}`);
  });
  document.querySelectorAll('input[placeholder], textarea[placeholder]').forEach(el => {
    if (!visible(el)) return;
    const labelled = (el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`)) || el.closest('label') || el.getAttribute('aria-labelledby');
    if (!labelled) c18.push(`no visible label: ${describe(el)}`);
  });

  return {
    domText, title: document.title, c3, c4, c5,
    c7: { count: c7count, samples: c7samples },
    c10: c10.slice(0, 50),
    c11: { colors: [...off.entries()].sort((a, b) => b[1] - a[1]).map(([c, n]) => `${c} x${n}`), elements: offElements, tokens: tokens.size },
    c13: { tables: tables.length, issues: c13 },
    c14: { h1: heads.filter(h => h.tagName === 'H1').length, skipped, lang: document.documentElement.lang || '', title: document.title },
    c16: { alerts: alerts.length, samples: alerts.slice(0, 5).map(describe) },
    c18,
  };
}

// C9: anything still moving under prefers-reduced-motion (loaders excepted)
export function measureMotion(): string[] {
  const secs = (v: string) => Math.max(0, ...v.split(',').map(s => s.trim().endsWith('ms') ? parseFloat(s) / 1000 : parseFloat(s) || 0));
  const out: string[] = [];
  document.querySelectorAll('body *').forEach(el => {
    if (el.closest('[role=progressbar], [class*="spin"], [class*="loader"]')) return;
    const s = getComputedStyle(el);
    const tag = `${el.tagName.toLowerCase()}${typeof (el as HTMLElement).className === 'string' && (el as HTMLElement).className.trim() ? '.' + (el as HTMLElement).className.trim().split(/\s+/)[0] : ''}`;
    if (s.animationName !== 'none' && secs(s.animationDuration) > 0.01) out.push(`animation ${s.animationName} ${s.animationDuration} on ${tag}`);
    if (s.transitionProperty !== 'none' && secs(s.transitionDuration) > 0.01) out.push(`transition ${s.transitionProperty} ${s.transitionDuration} on ${tag}`);
  });
  return out;
}

// C8: the focused element shows an outline or ring of at least 2 px
export function focusIndicator(): { el: string; ok: boolean } | null {
  const el = document.activeElement as HTMLElement | null;
  if (!el || el === document.body) return null;
  const s = getComputedStyle(el);
  const outline = s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 2;
  // box-shadow rings: "rgb(...) 0px 0px 0px 2px" per shadow; the fourth length is the spread
  const ring = s.boxShadow !== 'none' && s.boxShadow.split(/,(?![^(]*\))/).some(sh => {
    const px = (sh.replace(/rgba?\([^)]*\)/g, '').match(/-?[\d.]+px/g) || []).map(parseFloat);
    return (px[3] || 0) >= 2;
  });
  const text = (el.textContent || el.getAttribute('aria-label') || (el as HTMLInputElement).placeholder || '').trim().slice(0, 30);
  return { el: `${el.tagName.toLowerCase()}${text ? ` "${text}"` : ''}`, ok: outline || ring };
}

// C12: state of the page after an empty submit of its first form
export function formState(): { summaryLinks: number; invalid: number; titleError: boolean; focus: string; onSubmit: boolean } {
  const visible = (el: Element) => el.getBoundingClientRect().height > 1;
  const summary = Array.from(document.querySelectorAll('[role=alert], .ui-error-summary, [class*="error-summary"]'))
    .filter(el => visible(el) && el.querySelector('a[href^="#"]'));
  const a = document.activeElement as HTMLElement | null;
  return {
    summaryLinks: summary.reduce((n, el) => n + el.querySelectorAll('a[href^="#"]').length, 0),
    invalid: document.querySelectorAll('[aria-invalid="true"]').length,
    titleError: document.title.startsWith('Error:'),
    focus: a && a !== document.body ? `${a.tagName.toLowerCase()}${a.id ? '#' + a.id : ''}` : 'body',
    onSubmit: !!a && a.matches('button[type=submit], input[type=submit], form button:not([type])'),
  };
}
