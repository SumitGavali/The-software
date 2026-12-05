import type { ReactNode } from 'react'
import { AlertCircle, LoaderCircle, RefreshCw } from 'lucide-react'
import { ApiError } from '../lib/api'

export function PageHeading({ title, description, actions }: {
  title: string
  description?: string
  actions?: ReactNode
}) {
  return <div className="page-heading">
    <div><h1>{title}</h1>{description && <p>{description}</p>}</div>
    {actions && <div className="heading-actions">{actions}</div>}
  </div>
}

export function Button({ children, variant = 'primary', className = '', ...props }: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary' | 'secondary' | 'quiet' | 'danger'
}) {
  return <button className={`button button-${variant} ${className}`} {...props}>{children}</button>
}

export function StatusBadge({ value }: { value?: string | null }) {
  const label = value?.replaceAll('_', ' ') || 'Unknown'
  const normalized = value?.toLowerCase() ?? ''
  const tone = /ready|completed|confirmed|resolved|approved/.test(normalized) ? 'green'
    : /block|critical|failed|rejected/.test(normalized) ? 'red'
      : /review|warning|processing|queued|pending|needs/.test(normalized) ? 'amber' : 'neutral'
  return <span className={`badge badge-${tone}`}>{label}</span>
}

export function LoadingState({ label = 'Loading data…' }: { label?: string }) {
  return <div className="state-box" role="status"><LoaderCircle className="spin" size={18} />{label}</div>
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const apiError = error instanceof ApiError ? error : null
  return <div className="state-box state-error" role="alert">
    <AlertCircle size={18} />
    <span>{error instanceof Error ? error.message : 'The request could not be completed.'}
      {apiError?.status === 409 && <small> Your saved data has not been overwritten.</small>}
    </span>
    {onRetry && <Button variant="secondary" onClick={onRetry}><RefreshCw size={14} /> Retry</Button>}
  </div>
}

export function EmptyState({ title, detail, action }: { title: string; detail: string; action?: ReactNode }) {
  return <div className="empty-state"><div className="empty-mark">—</div><h3>{title}</h3><p>{detail}</p>{action}</div>
}

export function DataState({ isLoading, error, retry, children }: {
  isLoading: boolean
  error: unknown
  retry: () => void
  children: ReactNode
}) {
  if (isLoading) return <LoadingState />
  if (error) return <ErrorState error={error} onRetry={retry} />
  return <>{children}</>
}

export function formatDate(value?: string) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })
}
