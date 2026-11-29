import type { ReactNode } from 'react';
import { Icon, type IconName } from './icons';
import { cx } from './cx';

export type Tone = 'neutral' | 'info' | 'success' | 'warning' | 'danger';

// Each status tone has its own icon shape, so status never rests on colour alone.
export const TONE_ICON: Record<Tone, IconName | null> = {
  neutral: null,
  info: 'info',
  success: 'check-circle',
  warning: 'alert-triangle',
  danger: 'alert-octagon',
};

type BadgeProps = {
  tone?: Tone;
  // true: the tone's icon; false: none; or a named icon
  icon?: boolean | IconName;
  className?: string;
  children: ReactNode;
} & Record<`data-${string}`, string>;

// A short label for a status or category. The text must make sense without the colour.
export function Badge({ tone = 'neutral', icon = true, className, children, ...data }: BadgeProps) {
  const name = icon === true ? TONE_ICON[tone] : icon || null;
  return (
    <span className={cx('ui-badge', `ui-badge--${tone}`, className)} {...data}>
      {name && <Icon name={name} size={16} />}
      <span>{children}</span>
    </span>
  );
}

export type RiskLevel = 'low' | 'moderate' | 'high';

const RISK: Record<RiskLevel, { tone: Tone; text: string; icon: IconName }> = {
  high: { tone: 'danger', text: 'High risk', icon: 'alert-octagon' },
  moderate: { tone: 'warning', text: 'Moderate risk', icon: 'alert-triangle' },
  low: { tone: 'success', text: 'Low risk', icon: 'check-circle' },
};

export const NOT_ENOUGH_DATA = 'Not enough data yet';

// A risk level as words, a distinct icon shape and colour. Anything other than low, moderate or high (missing,
// null, an unknown string) reads "Not enough data yet" rather than guessing. `value` adds a figure such as a
// percent or a rank after the level.
export function RiskBadge({ level, value, className }:
  { level: string | null | undefined; value?: ReactNode; className?: string }) {
  const known = level ? RISK[level.toLowerCase() as RiskLevel] : undefined;
  if (!known) {
    return (
      <Badge tone="neutral" icon="help-circle" className={cx('ui-badge--no-data', className)} data-risk="unknown">
        {NOT_ENOUGH_DATA}
      </Badge>
    );
  }
  return (
    <Badge tone={known.tone} icon={known.icon} className={className} data-risk={level!.toLowerCase()}>
      {known.text}{value != null && value !== '' && <span className="ui-badge__value"> {value}</span>}
    </Badge>
  );
}
