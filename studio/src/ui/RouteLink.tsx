import type { AnchorHTMLAttributes, ReactNode } from 'react';

interface RouteLinkProps extends Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href'> { to: string; children: ReactNode }

export function Link({ to, children, ...props }: RouteLinkProps) {
  return <a href={to} {...props}>{children}</a>;
}
