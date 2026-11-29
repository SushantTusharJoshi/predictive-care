import { describe, expect, it } from 'vitest';
import { render } from '@testing-library/react';
import { Badge, NOT_ENOUGH_DATA, RiskBadge } from '../../components/ui';

// Risk and status are never colour alone: each level has words and its own icon shape, and colour on top.

function parts(el: HTMLElement) {
  const badge = el.querySelector('.ui-badge') as HTMLElement;
  const svg = badge.querySelector('svg');
  return { badge, text: badge.textContent?.trim(), icon: svg?.innerHTML, tone: badge.className };
}

describe('RiskBadge', () => {
  it.each([
    ['high', 'High risk', 'ui-badge--danger'],
    ['moderate', 'Moderate risk', 'ui-badge--warning'],
    ['low', 'Low risk', 'ui-badge--success'],
    ['HIGH', 'High risk', 'ui-badge--danger'],
  ])('level %s reads "%s" with an icon and the %s colour', (level, text, tone) => {
    const { container } = render(<RiskBadge level={level} />);
    const p = parts(container);
    expect(p.text).toBe(text);
    expect(p.icon).toBeTruthy();
    expect(p.tone).toContain(tone);
  });

  it.each([null, undefined, '', 'unknown', 'severe'])('reads "Not enough data yet" for %s', level => {
    const { container } = render(<RiskBadge level={level} />);
    const p = parts(container);
    expect(p.text).toBe(NOT_ENOUGH_DATA);
    expect(p.text).toBe('Not enough data yet');
    expect(p.icon).toBeTruthy();
    expect(p.tone).toContain('ui-badge--neutral');
  });

  it('gives each level a different icon shape, so it reads without colour', () => {
    const icons = ['high', 'moderate', 'low', null].map(l => parts(render(<RiskBadge level={l} />).container).icon);
    expect(new Set(icons).size).toBe(4);
  });

  it('adds a figure after the level', () => {
    const { container } = render(<RiskBadge level="high" value="91.0%" />);
    expect(parts(container).text).toBe('High risk 91.0%');
  });

  it('hides its icon from screen readers, so the text is what is announced', () => {
    const { container } = render(<RiskBadge level="moderate" />);
    expect(container.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
  });
});

describe('Badge', () => {
  it('shows the tone icon for status tones and none for neutral', () => {
    const { container } = render(<div><Badge tone="danger">Overdue</Badge><Badge>Nurse</Badge></div>);
    const [danger, neutral] = Array.from(container.querySelectorAll('.ui-badge'));
    expect(danger.querySelector('svg')).toBeTruthy();
    expect(neutral.querySelector('svg')).toBeNull();
    expect(neutral.textContent).toBe('Nurse');
  });
});
