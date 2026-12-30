import type { ReactNode } from "react";

type Props = { caption: string; columns: { label: string; numeric?: boolean }[]; children: ReactNode };

export function Table({ caption, columns, children }: Props) {
  return (
    // The wrapper scrolls, so keyboard users must be able to focus it.
    <div className="table-wrap" role="region" aria-label={caption} tabIndex={0}>
      <table>
        <caption>{caption}</caption>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.label} scope="col" className={c.numeric ? "num" : undefined}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}
