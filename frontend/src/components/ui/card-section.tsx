import type { ReactNode } from 'react'

/** A titled white panel on the canvas. `icon` is accepted for older callers and not shown:
 * the portal uses plain titled panels. */
export function SectionCard({
  title,
  action,
  children,
  className = '',
}: {
  title: string
  icon?: ReactNode
  action?: ReactNode
  children: ReactNode
  className?: string
}) {
  const id = `section-${title.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`
  return (
    <section aria-labelledby={id} className={`rounded-lg bg-white shadow-card ${className}`}>
      <header className="flex items-center gap-2 border-b border-hairline px-5 py-3">
        <h2 id={id} className="flex-1 text-[0.95rem] text-ink">
          {title}
        </h2>
        {action}
      </header>
      <div className="px-5 py-4">{children}</div>
    </section>
  )
}
