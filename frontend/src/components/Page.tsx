import type { ReactNode } from "react";

type Props = { title: string; description?: string; actions?: ReactNode; children?: ReactNode };

export function Page({ title, description, actions, children }: Props) {
  return (
    <main className="page" id="main">
      <header className="page-header">
        <div className="page-heading">
          <h1>{title}</h1>
          {description && <p className="page-description">{description}</p>}
        </div>
        {actions && <div className="page-actions">{actions}</div>}
      </header>
      {children}
    </main>
  );
}
