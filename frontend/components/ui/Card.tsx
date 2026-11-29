import { useId, type ReactNode } from 'react';
import { cx } from './cx';

type CardProps = {
  title?: ReactNode;
  // heading level of the title; h2 directly under the page h1, h3 inside a titled section
  titleAs?: 'h2' | 'h3';
  description?: ReactNode;
  actions?: ReactNode;
  // section (the default when titled) is a landmark-like group named by its title; div for plain boxes
  as?: 'section' | 'div' | 'article';
  padding?: 'md' | 'lg';
  className?: string;
  children?: ReactNode;
} & Record<`data-${string}`, string>;

// A surface that groups related content. A titled card is a <section> named by its heading.
export function Card({ title, titleAs = 'h2', description, actions, as, padding = 'md', className, children, ...data }: CardProps) {
  const id = useId();
  const Tag = as ?? (title ? 'section' : 'div');
  const Heading = titleAs;
  return (
    <Tag className={cx('ui-card', padding === 'lg' && 'ui-card--lg', className)}
      aria-labelledby={title && Tag !== 'div' ? id : undefined} {...data}>
      {(title || actions) && (
        <div className="ui-card__header">
          <div>
            {title && <Heading id={id} className="ui-card__title">{title}</Heading>}
            {description && <p className="ui-card__description">{description}</p>}
          </div>
          {actions && <div className="ui-card__actions">{actions}</div>}
        </div>
      )}
      {children}
    </Tag>
  );
}
