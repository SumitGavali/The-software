import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { z } from 'zod'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import {
  ArrowLeft, ArrowRight, Bell, Check, ChevronLeft, ChevronRight,
  CircleHelp, Clipboard, Download, FilePlus2, FileText, Filter, LoaderCircle,
  Plus, RefreshCw, Search, Upload, X, Activity,
} from 'lucide-react'
import { api, ApiError, asPage, getAccessToken, storeAccessToken, type PageResult } from './lib/api'
import type { Customer, Evidence, Finding, Rfq, User } from './lib/types'
import { Button, DataState, EmptyState, ErrorState, formatDate, LoadingState, PageHeading, StatusBadge } from './components/ui'

type ActivityEvent = { id: string; actor?: string; action?: string; target?: string; created_at?: string }

declare global {
  interface Window {
    google?: {
      accounts: {
        id: {
          initialize: (options: { client_id: string; callback: (response: { credential: string }) => void }) => void
          renderButton: (element: HTMLElement, options: { theme: 'outline'; size: 'large'; text: 'signin_with' | 'signup_with'; width: number }) => void
        }
      }
    }
  }
}

function GoogleSignInButton({ text, onCredential }: {
  text: 'signin_with' | 'signup_with'
  onCredential: (credential: string) => void
}) {
  const target = useRef<HTMLDivElement>(null)
  const onCredentialRef = useRef(onCredential)
  const [loadError, setLoadError] = useState(false)
  onCredentialRef.current = onCredential
  const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID
  useEffect(() => {
    if (!clientId || !target.current) return
    let active = true
    const renderButton = () => {
      if (!active || !target.current || !window.google) return
      setLoadError(false)
      window.google.accounts.id.initialize({
        client_id: clientId,
        callback: ({ credential }) => onCredentialRef.current(credential),
      })
      window.google.accounts.id.renderButton(target.current, { theme: 'outline', size: 'large', text, width: 330 })
    }
    const handleScriptError = () => setLoadError(true)
    let script = document.querySelector<HTMLScriptElement>('script[data-google-identity]')
    if (window.google) {
      renderButton()
    } else {
      if (!script) {
        script = document.createElement('script')
        script.src = 'https://accounts.google.com/gsi/client'
        script.async = true
        script.defer = true
        script.dataset.googleIdentity = 'true'
        document.head.appendChild(script)
      }
      script.addEventListener('load', renderButton)
      script.addEventListener('error', handleScriptError, { once: true })
    }
    return () => {
      active = false
      script?.removeEventListener('load', renderButton)
      script?.removeEventListener('error', handleScriptError)
    }
  }, [clientId, text])
  if (!clientId) return <p className="field-help">Google sign-in is unavailable until a Google OAuth client ID is configured.</p>
  if (loadError) return <p className="field-help" role="alert">Google sign-in could not load. Check your connection and try again.</p>
  return <div className="google-signin" ref={target} />
}

type Summary = {
  needing_review?: number
  blocked?: number
  ready_for_quotation?: number
  failed_jobs?: number
  assigned_to_me?: number
  recent_activity?: ActivityEvent[]
}

function useResource<T>(key: unknown[], path: string, enabled = true) {
  return useQuery({
    queryKey: key,
    queryFn: ({ signal }) => api.get<T>(path, signal),
    enabled,
  })
}

function customerName(rfq: Rfq) {
  return typeof rfq.customer === 'string' ? rfq.customer : rfq.customer?.name ?? rfq.customer_name ?? '—'
}

function rfqReference(rfq: Rfq) {
  return rfq.reference ?? rfq.rfq_reference ?? rfq.customer_reference ?? '—'
}

function lifecycle(rfq: Rfq) {
  return rfq.lifecycle_status ?? rfq.status
}

function ownerName(rfq: Rfq) {
  return typeof rfq.owner === 'string' ? rfq.owner : rfq.owner?.full_name ?? rfq.owner?.name ?? rfq.owner_name ?? '—'
}

function queryErrorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'The request could not be completed.'
}

const productTourSteps = [
  {
    title: 'Capture each request',
    heading: 'Keep every RFQ in one workspace',
    description: 'Create a request, assign an owner, set a due date and follow its status from first review to handoff.',
    rows: [
      ['RFQ reference', 'RFQ-2048'],
      ['Customer', 'Northstar Components'],
      ['Process', 'CNC machining'],
      ['Status', 'Review required'],
    ],
    note: 'Search and filter requests by customer, process, owner or status.',
  },
  {
    title: 'Read source files',
    heading: 'Bring the documents into the review',
    description: 'Upload drawings, emails, spreadsheets and specifications. Extracted details stay connected to their source so your team can check them.',
    rows: [
      ['Customer request.pdf', 'Processed'],
      ['Part drawing rev B.pdf', 'Processed'],
      ['Material', 'Aluminium 6061 · page 2'],
      ['Quantity', '250 · request spreadsheet'],
    ],
    note: 'Unclear or unreadable files are flagged for a person to review.',
  },
  {
    title: 'Review with evidence',
    heading: 'Spot gaps and resolve differences',
    description: 'Check extracted fields, missing requirements and conflicting values. Confirm or correct information before it moves forward.',
    rows: [
      ['Material grade', 'Confirmed · drawing page 2'],
      ['Surface finish', 'Missing · needs review'],
      ['Drawing revision', 'Conflict · A vs B'],
      ['Decision history', 'Recorded with source'],
    ],
    note: 'The tool highlights findings; your team makes the decisions.',
  },
  {
    title: 'Use your own process',
    heading: 'Make checks fit the way you work',
    description: 'Set up process checklists and cost-driver rules for the details your team needs to review on each kind of job.',
    rows: [
      ['Machining checklist', '6 requirements'],
      ['Material certificate', 'Required'],
      ['Tight tolerance', 'Flag for review'],
      ['Conditional checks', 'Applied when relevant'],
    ],
    note: 'Admins can manage templates and rules for their organisation.',
  },
  {
    title: 'Find useful context',
    heading: 'Learn from your own quote history',
    description: 'Search imported historical quotes for similar work. Past records provide context for your team; they are not automatic price recommendations.',
    rows: [
      ['Similar part', 'Bracket · 82% match'],
      ['Process', 'CNC machining'],
      ['Previous record', 'Quote history · 2025'],
      ['Team access', 'Roles and activity history'],
    ],
    note: 'Your organisation’s records stay in its private workspace.',
  },
  {
    title: 'Share a clear handoff',
    heading: 'Know what is ready to move forward',
    description: 'See readiness blockers, resolve the required checks and create Excel or PDF handoff reports for the requests you choose.',
    rows: [
      ['Readiness', '2 items to review'],
      ['Open issues', 'Clearly listed'],
      ['Export format', 'Excel or PDF'],
      ['Activity', 'Review decisions recorded'],
    ],
    note: 'Unresolved items can remain visible in the handoff instead of being hidden.',
  },
] as const

export function DemoPage() {
  const [activeStep, setActiveStep] = useState(0)
  const step = productTourSteps[activeStep]
  const isLastStep = activeStep === productTourSteps.length - 1
  const goToStep = (nextStep: number) => {
    setActiveStep(Math.max(0, Math.min(productTourSteps.length - 1, nextStep)))
  }
  return <main className="product-demo">
    <header className="demo-header">
      <Link className="brand demo-brand" to="/login" aria-label="RFQ Desk sign in">
        <span className="brand-mark">RQ</span><span><strong>RFQ Desk</strong><small>Quotation workspace</small></span>
      </Link>
      <nav aria-label="Demo navigation">
        <Link className="demo-signin-link" to="/login">Sign in</Link>
        <Link className="button button-primary" to="/signup">Create an account</Link>
      </nav>
    </header>
    <section className="demo-intro">
      <span className="demo-eyebrow">A guided product tour</span>
      <h1>From incoming request to a clear quote handoff.</h1>
      <p>RFQ Desk brings request details, source documents, review checks and team decisions together, so your team can spend less time chasing information and more time reviewing it.</p>
      <div className="demo-promise"><Check size={16} /> Explore every step with sample data. No account or payment needed.</div>
    </section>
    <section className="demo-tour" aria-label="Interactive product tour">
      <div className="demo-step-list" aria-label="Tour steps">
        {productTourSteps.map((item, index) => <button
          key={item.title}
          type="button"
          className={`demo-step-button ${index === activeStep ? 'demo-step-active' : ''}`}
          aria-label={`Step ${index + 1}: ${item.title}`}
          aria-current={index === activeStep ? 'step' : undefined}
          onClick={() => goToStep(index)}
        >
          <span className="demo-step-number">{index < activeStep ? <Check size={14} /> : index + 1}</span>
          <span>{item.title}</span>
        </button>)}
      </div>
      <div className="demo-tour-content" aria-live="polite">
        <div className="demo-copy">
          <span className="demo-eyebrow">Step {activeStep + 1} of {productTourSteps.length}</span>
          <h2>{step.heading}</h2>
          <p>{step.description}</p>
          <ul className="demo-benefits">
            {step.rows.map(([label, value]) => <li key={label}><Check size={15} /><span><strong>{label}:</strong> {value}</span></li>)}
          </ul>
          <div className="demo-note">{step.note}</div>
        </div>
        <div className="demo-preview" aria-label={`Illustrative ${step.title.toLowerCase()} screen`}>
          <div className="demo-preview-heading">
            <div><span className="demo-window-dots"><i /><i /><i /></span><strong>{step.title}</strong></div>
            <span className="demo-sample-label">Sample data</span>
          </div>
          <div className="demo-preview-body">
            <div className="demo-preview-toolbar"><span>RFQ-2048</span><span className="demo-status">In review</span></div>
            <div className="demo-preview-rows">
              {step.rows.map(([label, value], index) => <div className="demo-preview-row" key={label}>
                <span>{label}</span><strong className={index === 1 && activeStep === 2 ? 'demo-warning' : ''}>{value}</strong>
              </div>)}
            </div>
            <div className="demo-preview-note"><Check size={15} /> {step.note}</div>
          </div>
        </div>
      </div>
      <div className="demo-tour-controls">
        <button className="button button-secondary" type="button" onClick={() => goToStep(activeStep - 1)} disabled={activeStep === 0}>
          <ArrowLeft size={15} /> Previous
        </button>
        <span className="demo-progress-label">{activeStep + 1} / {productTourSteps.length}</span>
        {isLastStep
          ? <Link className="button button-primary" to="/signup">Create your workspace <ArrowRight size={15} /></Link>
          : <button className="button button-primary" type="button" onClick={() => goToStep(activeStep + 1)}>Next: {productTourSteps[activeStep + 1].title} <ArrowRight size={15} /></button>}
      </div>
    </section>
    <section className="demo-value" aria-labelledby="demo-value-title">
      <span className="demo-eyebrow">Built for clearer RFQ reviews</span>
      <h2 id="demo-value-title">A more dependable way to prepare a quote.</h2>
      <div className="demo-value-grid">
        <article><h3>Less back-and-forth</h3><p>Keep request details and source documents together, with clear owners and next steps.</p></article>
        <article><h3>Fewer missed details</h3><p>Surface missing requirements and document conflicts before a request is marked ready.</p></article>
        <article><h3>Decisions you can follow</h3><p>Keep evidence, review choices and handoff reports easy for the team to check.</p></article>
      </div>
      <Link className="button button-primary" to="/signup">Set up your workspace <ArrowRight size={15} /></Link>
    </section>
    <footer className="demo-footer">RFQ Desk helps organise the review. Your team stays in control of quote decisions.</footer>
  </main>
}

export function LoginPage() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [message, setMessage] = useState('')
  const schema = z.object({
    email: z.string().email('Enter a valid email address.'),
    password: z.string().min(1, 'Password is required.'),
  })
  const form = useForm<z.infer<typeof schema>>({ resolver: zodResolver(schema) })
  const login = useMutation({
    mutationFn: (values: z.infer<typeof schema>) => api.post<{ access_token?: string; token?: string }>('/auth/login', {
      email: values.email,
      password: values.password,
    }),
    onSuccess: async (result) => {
      const token = result.access_token ?? result.token
      if (token) storeAccessToken(token)
      await queryClient.invalidateQueries({ queryKey: ['auth', 'me'] })
      navigate('/', { replace: true })
    },
    onError: (error) => setMessage(queryErrorMessage(error)),
  })
  const googleLogin = useMutation({
    mutationFn: (credential: string) => api.post<{ access_token: string }>('/auth/google', { credential }),
    onSuccess: async (result) => {
      storeAccessToken(result.access_token)
      await queryClient.invalidateQueries({ queryKey: ['auth', 'me'] })
      navigate('/', { replace: true })
    },
    onError: (error) => setMessage(queryErrorMessage(error)),
  })
  return <main className="login-page">
    <section className="login-panel">
      <div className="brand login-brand"><div className="brand-mark">RQ</div><div><strong>RFQ Desk</strong><small>Quotation workspace</small></div></div>
      <h1>Sign in</h1>
      <p className="muted">Access your organisation’s RFQ review workspace.</p>
      <Link className="login-demo-link" to="/demo"><span><strong>New to RFQ Desk?</strong><small>Take the free tour and explore all features with sample data.</small></span><span className="button button-secondary">Start tour <ArrowRight size={14} /></span></Link>
      {message && <div className="form-alert" role="alert">{message}</div>}
      <form className="form-stack" onSubmit={form.handleSubmit((values) => login.mutate(values))}>
        <label>Email address<input type="email" autoComplete="username" {...form.register('email')} /></label>
        {form.formState.errors.email && <small className="field-error">{form.formState.errors.email.message}</small>}
        <label>Password<input type="password" autoComplete="current-password" {...form.register('password')} /></label>
        {form.formState.errors.password && <small className="field-error">{form.formState.errors.password.message}</small>}
        <Button type="submit" disabled={login.isPending}>{login.isPending ? 'Signing in…' : 'Sign in'}</Button>
      </form>
      <GoogleSignInButton text="signin_with" onCredential={(credential) => googleLogin.mutate(credential)} />
      <p className="login-footnote">New to RFQ Desk? <Link to="/signup">Create an organisation account</Link></p>
      <p className="login-footnote">Your organisation’s documents and quote records remain private.</p>
    </section>
  </main>
}

export function SignupPage() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [message, setMessage] = useState('')
  const schema = z.object({
    organisation_name: z.string().trim().min(2, 'Organisation name must be at least 2 characters.'),
    full_name: z.string().trim().min(1, 'Enter your name.'),
    email: z.string().email('Enter a valid email address.'),
    password: z.string().min(10, 'Password must be at least 10 characters.'),
  })
  const form = useForm<z.infer<typeof schema>>({ resolver: zodResolver(schema) })
  const register = useMutation({
    mutationFn: (values: z.infer<typeof schema>) => api.post<{ access_token: string }>('/auth/register', values),
    onSuccess: async (result) => {
      storeAccessToken(result.access_token)
      await queryClient.invalidateQueries({ queryKey: ['auth', 'me'] })
      navigate('/', { replace: true })
    },
    onError: (error) => setMessage(queryErrorMessage(error)),
  })
  const googleRegister = useMutation({
    mutationFn: (input: { credential: string; organisation_name: string }) => api.post<{ access_token: string }>('/auth/google', input),
    onSuccess: async (result) => {
      storeAccessToken(result.access_token)
      await queryClient.invalidateQueries({ queryKey: ['auth', 'me'] })
      navigate('/', { replace: true })
    },
    onError: (error) => setMessage(queryErrorMessage(error)),
  })
  const registerWithGoogle = (credential: string) => {
    const organisationName = form.getValues('organisation_name').trim()
    if (organisationName.length < 2) {
      form.setError('organisation_name', { message: 'Enter your organisation name before continuing with Google.' })
      return
    }
    googleRegister.mutate({ credential, organisation_name: organisationName })
  }
  return <main className="login-page">
    <section className="login-panel">
      <div className="brand login-brand"><div className="brand-mark">RQ</div><div><strong>RFQ Desk</strong><small>Quotation workspace</small></div></div>
      <h1>Create your account</h1>
      <p className="muted">Set up an organisation workspace for your team.</p>
      {message && <div className="form-alert" role="alert">{message}</div>}
      <form className="form-stack" onSubmit={form.handleSubmit((values) => register.mutate(values))}>
        <label>Organisation name<input autoComplete="organization" {...form.register('organisation_name')} /></label>
        {form.formState.errors.organisation_name && <small className="field-error">{form.formState.errors.organisation_name.message}</small>}
        <label>Your name<input autoComplete="name" {...form.register('full_name')} /></label>
        {form.formState.errors.full_name && <small className="field-error">{form.formState.errors.full_name.message}</small>}
        <label>Email address<input type="email" autoComplete="email" {...form.register('email')} /></label>
        {form.formState.errors.email && <small className="field-error">{form.formState.errors.email.message}</small>}
        <label>Create password<input type="password" autoComplete="new-password" {...form.register('password')} /></label>
        {form.formState.errors.password && <small className="field-error">{form.formState.errors.password.message}</small>}
        <small className="field-help">Use at least 10 characters. This account will be the organisation administrator.</small>
        <Button type="submit" disabled={register.isPending}>{register.isPending ? 'Creating account…' : 'Create account'}</Button>
      </form>
      <GoogleSignInButton text="signup_with" onCredential={registerWithGoogle} />
      <p className="login-footnote">Already have an account? <Link to="/login">Sign in</Link></p>
    </section>
  </main>
}

export function AcceptInvitationPage() {
  const [params] = useSearchParams()
  const token = params.get('token') ?? ''
  const navigate = useNavigate()
  const [errorText, setErrorText] = useState('')
  const schema = z.object({
    full_name: z.string().trim().min(1, 'Enter your name.'),
    password: z.string().min(10, 'Password must be at least 10 characters.'),
  })
  const form = useForm<z.infer<typeof schema>>({ resolver: zodResolver(schema) })
  const accept = useMutation({
    mutationFn: (values: z.infer<typeof schema>) => api.post<{ access_token: string }>('/auth/accept-invitation', { ...values, token }),
    onSuccess: (result) => {
      storeAccessToken(result.access_token)
      navigate('/', { replace: true })
    },
    onError: (error) => setErrorText(queryErrorMessage(error)),
  })
  return <main className="login-page"><section className="login-panel">
    <div className="brand login-brand"><div className="brand-mark">RQ</div><div><strong>RFQ Desk</strong><small>Quotation workspace</small></div></div>
    <h1>Accept invitation</h1>
    <p className="muted">Set up your organisation account. Invitation links expire after seven days.</p>
    {!token && <div className="form-alert">Invitation token is missing. Ask your organisation admin for a valid link.</div>}
    {errorText && <div className="form-alert" role="alert">{errorText}</div>}
    <form className="form-stack" onSubmit={form.handleSubmit((values) => accept.mutate(values))}>
      <label>Your name<input autoComplete="name" {...form.register('full_name')} /></label>
      {form.formState.errors.full_name && <small className="field-error">{form.formState.errors.full_name.message}</small>}
      <label>Create password<input type="password" autoComplete="new-password" {...form.register('password')} /></label>
      {form.formState.errors.password && <small className="field-error">{form.formState.errors.password.message}</small>}
      <small className="field-help">Use at least 10 characters. Choose a unique password.</small>
      <Button type="submit" disabled={!token || accept.isPending}>{accept.isPending ? 'Setting up…' : 'Accept invitation'}</Button>
    </form>
  </section></main>
}

export function DashboardPage() {
  const query = useResource<Summary>(['dashboard'], '/dashboard/summary')
  const summary = query.data
  const cards = [
    { title: 'Needing review', value: summary?.needing_review, tone: 'amber', href: '/rfqs?status=review_required' },
    { title: 'Blocked', value: summary?.blocked, tone: 'red', href: '/rfqs?status=blocked' },
    { title: 'Ready for quotation', value: summary?.ready_for_quotation, tone: 'green', href: '/rfqs?status=ready_for_quotation' },
    { title: 'Failed processing jobs', value: summary?.failed_jobs, tone: 'neutral', href: '/reports?tab=processing' },
    { title: 'Assigned to me', value: summary?.assigned_to_me, tone: 'neutral', href: '/rfqs?assigned_to_me=true' },
  ]
  return <div className="page">
    <PageHeading title="Dashboard" description="RFQ intake and review status for your organisation." />
    <DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
      {summary && <div className="metric-grid">
        {cards.map(({ title, value, tone, href }) => <Link key={title} className={`metric-card metric-${tone}`} to={href}>
          <span>{title}</span><strong>{value ?? '—'}</strong><small>View RFQs <ArrowRight size={13} /></small>
        </Link>)}
      </div>}
      {!query.isLoading && !query.error && !summary && <EmptyState title="Dashboard data unavailable" detail="The service returned no summary data. No counts are fabricated." />}
    </DataState>
    <section className="panel dashboard-lower">
      <div className="section-title"><div><h2>Recent activity</h2><p>Latest review and processing events.</p></div><Link to="/reports/audit" className="text-link">View audit trail <ArrowRight size={14} /></Link></div>
      <ActivityFeed />
    </section>
    <div className="dashboard-note"><CircleHelp size={15} /> Counts are sourced from the service. No quotation prices are calculated here.</div>
  </div>
}

function ActivityFeed() {
  const query = useResource<ActivityEvent[] | PageResult<ActivityEvent>>(['activity', 'recent'], '/audit/events?limit=8')
  const events = asPage(query.data).items
  return <DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
    {events.length ? <div className="activity-list">{events.map((event) => <div key={event.id} className="activity-row">
      <span className="activity-mark"><Check size={13} /></span><div><strong>{event.action ?? 'Activity recorded'}</strong><p>{event.actor ?? 'User'}{event.target ? ` · ${event.target}` : ''}</p></div>
      <time>{formatDate(event.created_at)}</time>
    </div>)}</div> : <EmptyState title="No activity recorded" detail="Review and processing events will appear here when available." />}
  </DataState>
}

export function RfqListPage() {
  const [params, setParams] = useSearchParams()
  const page = Math.max(1, Number(params.get('page') ?? 1))
  const search = params.get('search') ?? ''
  const status = params.get('status') ?? ''
  const process = params.get('process') ?? ''
  const customerId = params.get('customer_id') ?? ''
  const assignedToMe = params.get('assigned_to_me') ?? ''
  const sort = params.get('sort') ?? 'updated_at'
  const direction = params.get('direction') ?? 'desc'
  const pageSize = 20
  const url = `/rfqs?page=${page}&page_size=${pageSize}&sort=${encodeURIComponent(sort)}&direction=${direction}${search ? `&search=${encodeURIComponent(search)}` : ''}${status ? `&status=${encodeURIComponent(status)}` : ''}${process ? `&process=${encodeURIComponent(process)}` : ''}${customerId ? `&customer_id=${encodeURIComponent(customerId)}` : ''}${assignedToMe ? `&assigned_to_me=${encodeURIComponent(assignedToMe)}` : ''}`
  const query = useResource<Rfq[] | PageResult<Rfq>>(['rfqs', page, search, status, process, customerId, assignedToMe, sort, direction], url)
  const result = asPage(query.data)
  const totalPages = Math.max(1, Math.ceil(result.total / pageSize))
  const update = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    if (key !== 'page') next.delete('page')
    setParams(next)
  }
  const sortBy = (field: string) => {
    const nextDirection = sort === field && direction === 'asc' ? 'desc' : 'asc'
    const next = new URLSearchParams(params)
    next.set('sort', field)
    next.set('direction', nextDirection)
    next.delete('page')
    setParams(next)
  }
  return <div className="page">
    <PageHeading title="RFQ Workspace" description="Search and track incoming quotation requests." actions={<Link className="button button-primary" to="/rfqs/new"><Plus size={16} /> Create RFQ</Link>} />
    <section className="panel">
      <div className="filter-bar">
        <label className="search-field"><Search size={16} /><input placeholder="Search reference or customer" value={search} onChange={(event) => update('search', event.target.value)} /></label>
        <label className="compact-select"><Filter size={15} /><select aria-label="Filter by status" value={status} onChange={(event) => update('status', event.target.value)}>
          <option value="">All statuses</option><option value="draft">Draft</option><option value="review_required">Review required</option><option value="in_review">In review</option><option value="blocked">Blocked</option><option value="ready_for_quotation">Ready</option><option value="archived">Archived</option>
        </select></label>
        <label className="compact-select"><select aria-label="Filter by process" value={process} onChange={(event) => update('process', event.target.value)}>
          <option value="">All processes</option><option value="sheet_metal">Sheet metal</option><option value="machining">Machining</option><option value="turning">Turning</option><option value="enclosure">Enclosure</option>
        </select></label>
      </div>
      <DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
        {result.items.length ? <>
          <div className="table-scroll"><table><thead><tr>{[['reference', 'RFQ reference'], ['customer', 'Customer'], ['process', 'Process'], ['received_at', 'Received'], ['due_at', 'Due'], ['owner', 'Owner'], ['status', 'Lifecycle'], ['processing_status', 'Processing'], ['parts_count', 'Parts'], ['updated_at', 'Updated']].map(([key, label]) => <th key={key}><button className="sort-button" onClick={() => sortBy(key)}>{label}{sort === key ? direction === 'asc' ? ' ↑' : ' ↓' : ''}</button></th>)}</tr></thead>
            <tbody>{result.items.map((rfq) => <tr key={rfq.id}>
              <td><Link className="table-link" to={`/rfqs/${rfq.id}`}>{rfqReference(rfq)}</Link><small className="sub-cell">{rfq.customer_rfq_reference ?? rfq.customer_reference ?? ' '}</small></td>
              <td>{customerName(rfq)}</td><td>{rfq.process?.replaceAll('_', ' ') ?? '—'}</td>
              <td>{formatDate(rfq.received_at ?? rfq.received_date)}</td><td>{formatDate(rfq.due_at ?? rfq.due_date)}</td><td>{ownerName(rfq)}</td>
              <td><StatusBadge value={lifecycle(rfq)} /></td><td><StatusBadge value={rfq.processing_status} /></td>
              <td>{rfq.parts_count ?? '—'}</td><td>{formatDate(rfq.updated_at)}</td>
            </tr>)}</tbody></table></div>
          <div className="table-footer"><span>{result.total} RFQs</span><div className="pagination">
            <Button variant="secondary" disabled={page <= 1} aria-label="Previous page" onClick={() => update('page', String(page - 1))}><ChevronLeft size={15} /> Previous</Button>
            <span>Page {page} of {totalPages}</span>
            <Button variant="secondary" disabled={page >= totalPages} aria-label="Next page" onClick={() => update('page', String(page + 1))}>Next <ChevronRight size={15} /></Button>
          </div></div>
        </> : <EmptyState title="No RFQs found" detail={search || status || process ? 'Adjust or clear your filters and try again.' : 'Create the first RFQ to begin a review.'} action={<Link className="button button-primary" to="/rfqs/new"><Plus size={15} /> Create RFQ</Link>} />}
      </DataState>
    </section>
  </div>
}

export const rfqSchema = z.object({
  customer_id: z.string().min(1, 'Select a customer.'),
  customer_rfq_reference: z.string().min(1, 'Enter the customer RFQ reference.'),
  received_date: z.string().min(1, 'Select the received date.'),
  due_date: z.string().optional().transform((value) => value?.trim() || null),
  process: z.string().min(1, 'Select a process.'),
  priority: z.enum(['normal', 'high', 'urgent']),
  owner_id: z.string().optional().transform((value) => value?.trim() || null),
  notes: z.string().optional(),
}).refine((value) => !value.due_date || value.due_date >= value.received_date, {
  message: 'Due date cannot be before received date.',
  path: ['due_date'],
})

export function RfqCreatePage() {
  const navigate = useNavigate()
  const customerQuery = useResource<Customer[] | PageResult<Customer>>(['customers', 'select'], '/customers?page=1&page_size=100')
  const usersQuery = useResource<User[] | PageResult<User>>(['users', 'select'], '/users?page=1&page_size=100')
  const customers = asPage(customerQuery.data).items
  const users = asPage(usersQuery.data).items
  const form = useForm<z.input<typeof rfqSchema>, unknown, z.output<typeof rfqSchema>>({
    resolver: zodResolver(rfqSchema),
    defaultValues: { priority: 'normal', received_date: new Date().toISOString().slice(0, 10) },
  })
  const mutation = useMutation({
    mutationFn: (values: z.output<typeof rfqSchema>) => api.post<Rfq>('/rfqs', values),
    onSuccess: (rfq) => navigate(`/rfqs/${rfq.id}`),
  })
  return <div className="page narrow-page">
    <PageHeading title="Create RFQ" description="Start a new review record. Fields marked required must be supplied." actions={<Link className="button button-quiet" to="/rfqs"><ArrowLeft size={15} /> Back to RFQs</Link>} />
    <section className="panel form-panel">
      {mutation.error && <ErrorState error={mutation.error} />}
      <DataState isLoading={customerQuery.isLoading} error={customerQuery.error} retry={() => void customerQuery.refetch()}>
        <form className="form-grid" onSubmit={form.handleSubmit((values) => mutation.mutate(values))}>
          <label className="span-2">Customer <span className="required">*</span>
            <select {...form.register('customer_id')}><option value="">Select a customer</option>{customers.map((customer) => <option key={customer.id} value={customer.id}>{customer.name}</option>)}</select>
            {customers.length === 0 && <small className="field-help">Add a customer before creating an RFQ.</small>}
            {form.formState.errors.customer_id && <small className="field-error">{form.formState.errors.customer_id.message}</small>}
          </label>
          <label>Customer RFQ reference <span className="required">*</span><input {...form.register('customer_rfq_reference')} placeholder="e.g. RFQ-2026-041" />{form.formState.errors.customer_rfq_reference && <small className="field-error">{form.formState.errors.customer_rfq_reference.message}</small>}</label>
          <label>Process <span className="required">*</span><select {...form.register('process')}><option value="">Choose process</option><option value="sheet_metal">Sheet metal</option><option value="machining">Machining</option><option value="turning">Turning</option><option value="enclosure">Enclosure</option><option value="other">Other</option></select>{form.formState.errors.process && <small className="field-error">{form.formState.errors.process.message}</small>}</label>
          <label>Received date <span className="required">*</span><input type="date" {...form.register('received_date')} />{form.formState.errors.received_date && <small className="field-error">{form.formState.errors.received_date.message}</small>}</label>
          <label>Due date<input type="date" {...form.register('due_date')} />{form.formState.errors.due_date && <small className="field-error">{form.formState.errors.due_date.message}</small>}</label>
          <label>Priority<select {...form.register('priority')}><option value="normal">Normal</option><option value="high">High</option><option value="urgent">Urgent</option></select></label>
          <label>Owner<select {...form.register('owner_id')}><option value="">Unassigned</option>{users.map((user) => <option key={user.id} value={user.id}>{user.full_name ?? user.name ?? user.email}</option>)}</select>{usersQuery.error && <small className="field-error">User list unavailable; an owner cannot be selected.</small>}</label>
          <label className="span-2">Notes<textarea rows={4} {...form.register('notes')} placeholder="Context for the estimator" /></label>
          <div className="form-actions span-2"><Link className="button button-secondary" to="/rfqs">Cancel</Link><Button type="submit" disabled={mutation.isPending || customers.length === 0}>{mutation.isPending ? 'Saving…' : 'Save draft'}</Button></div>
        </form>
      </DataState>
    </section>
  </div>
}

const detailTabs = [
  ['overview', 'Overview'], ['documents', 'Documents'], ['extracted-data', 'Extracted data'],
  ['gaps', 'Gaps'], ['conflicts', 'Conflicts'], ['flags', 'Cost & special requirements'],
  ['revisions', 'Drawing revisions'], ['similar-quotes', 'Similar quotes'], ['activity', 'Activity / audit'],
]

export function RfqDetailPage() {
  const { id = '', section = 'overview' } = useParams()
  const queryClient = useQueryClient()
  const query = useResource<Rfq>(['rfq', id], `/rfqs/${encodeURIComponent(id)}`, Boolean(id))
  const readiness = useResource<{ is_ready?: boolean; blockers?: string[]; status?: string }>(['rfq', id, 'readiness'], `/rfqs/${encodeURIComponent(id)}/readiness`, Boolean(id))
  const [uploadError, setUploadError] = useState('')
  const uploadRef = useRef<HTMLInputElement>(null)
  const upload = useMutation({
    mutationFn: (files: FileList) => {
      const body = new FormData()
      Array.from(files).forEach((file) => body.append('files', file))
      return api.post(`/rfqs/${encodeURIComponent(id)}/documents`, body)
    },
    onSuccess: async () => {
      setUploadError('')
      await queryClient.invalidateQueries({ queryKey: ['rfq', id, 'documents'] })
    },
    onError: (error) => setUploadError(queryErrorMessage(error)),
  })
  const readyMutation = useMutation({
    mutationFn: () => api.post(`/rfqs/${encodeURIComponent(id)}/ready`),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['rfq', id] })
      await queryClient.invalidateQueries({ queryKey: ['rfq', id, 'readiness'] })
    },
  })
  if (query.isLoading) return <div className="page"><LoadingState label="Loading RFQ…" /></div>
  if (query.error) return <div className="page"><ErrorState error={query.error} onRetry={() => void query.refetch()} /></div>
  const rfq = query.data
  if (!rfq) return <div className="page"><EmptyState title="RFQ not found" detail="It may have been removed or you may not have access." /></div>
  const activeSection = detailTabs.some(([key]) => key === section) ? section : 'overview'
  return <div className="page rfq-detail-page">
    <div className="back-link"><Link to="/rfqs"><ArrowLeft size={14} /> RFQ Workspace</Link><span>/</span><span>{rfqReference(rfq)}</span></div>
    <div className="rfq-header">
      <div className="rfq-title"><div><span className="eyebrow">CUSTOMER RFQ · {rfq.customer_rfq_reference ?? rfq.customer_reference ?? '—'}</span><h1>{rfqReference(rfq)}</h1></div>
        <div className="rfq-badges"><StatusBadge value={lifecycle(rfq)} /><StatusBadge value={rfq.processing_status} /></div>
      </div>
      <div className="rfq-meta">
        <span><small>Customer</small><strong>{customerName(rfq)}</strong></span>
        <span><small>Due date</small><strong>{formatDate(rfq.due_at ?? rfq.due_date)}</strong></span>
        <span><small>Process</small><strong>{rfq.process?.replaceAll('_', ' ') ?? '—'}</strong></span>
        <span><small>Owner</small><strong>{ownerName(rfq)}</strong></span>
      </div>
      <div className="rfq-actions">
        <Button variant="secondary" onClick={() => uploadRef.current?.click()}><Upload size={15} /> Upload documents</Button>
        <input ref={uploadRef} className="visually-hidden" type="file" multiple accept=".pdf,.xlsx,.csv,.eml,.png,.jpg,.jpeg,.tif,.tiff" onChange={(event) => event.target.files && upload.mutate(event.target.files)} />
        {upload.isPending && <span className="inline-progress"><LoaderCircle size={14} className="spin" /> Uploading files…</span>}
        <Button disabled={!readiness.data?.is_ready || readyMutation.isPending} title={!readiness.data?.is_ready ? 'Complete required checks and resolve blockers first' : 'Mark ready for quotation'} onClick={() => readyMutation.mutate()}>
          <Check size={15} /> {readyMutation.isPending ? 'Saving…' : 'Mark ready'}
        </Button>
        <Link className="button button-quiet" to={`/reports?rfq_id=${encodeURIComponent(id)}`}><Download size={15} /> Export</Link>
      </div>
      {uploadError && <div className="form-alert">{uploadError}</div>}
      {readyMutation.error && <ErrorState error={readyMutation.error} />}
      {readiness.error && <ErrorState error={readiness.error} onRetry={() => void readiness.refetch()} />}
      {readiness.data && !readiness.data.is_ready && <div className="blocking-banner"><CircleHelp size={16} /><div><strong>Ready is blocked by backend review checks.</strong><span>{readiness.data.blockers?.length ? readiness.data.blockers.join(' · ') : 'Review required fields and resolve blocking conflicts.'}</span></div></div>}
    </div>
    <nav className="tabs rfq-tabs" aria-label="RFQ sections">{detailTabs.map(([key, label]) => <Link key={key} to={`/rfqs/${id}/${key}`} className={activeSection === key ? 'tab tab-active' : 'tab'}>{label}</Link>)}</nav>
    <div className="detail-content">
      {activeSection === 'overview' && <OverviewPanel rfq={rfq} readiness={readiness.data} />}
      {activeSection === 'documents' && <DocumentsPanel rfqId={id} />}
      {activeSection === 'extracted-data' && <ExtractionPanel rfqId={id} />}
      {activeSection === 'gaps' && <GapsPanel rfqId={id} />}
      {activeSection === 'conflicts' && <ConflictsPanel rfqId={id} />}
      {activeSection === 'flags' && <FlagsPanel rfqId={id} />}
      {activeSection === 'revisions' && <RevisionsPanel rfqId={id} />}
      {activeSection === 'similar-quotes' && <SimilarPanel rfqId={id} />}
      {activeSection === 'activity' && <RfqActivityPanel rfqId={id} />}
    </div>
  </div>
}

function OverviewPanel({ rfq, readiness }: { rfq: Rfq; readiness?: { is_ready?: boolean; blockers?: string[]; status?: string } }) {
  return <div className="overview-grid">
    <section className="panel"><div className="section-title"><div><h2>Review status</h2><p>Readiness is determined by the service.</p></div><StatusBadge value={readiness?.status ?? lifecycle(rfq)} /></div>
      {readiness?.blockers?.length ? <ul className="blocker-list">{readiness.blockers.map((item) => <li key={item}>{item}</li>)}</ul> : <div className="positive-note"><Check size={15} /> No readiness blockers reported.</div>}
    </section>
    <section className="panel"><div className="section-title"><div><h2>Next steps</h2><p>Continue the source-backed review.</p></div></div>
      <div className="next-step-list">{[['documents', 'Review uploaded documents'], ['extracted-data', 'Confirm candidate fields'], ['gaps', 'Resolve missing requirements'], ['conflicts', 'Resolve document conflicts']].map(([key, text]) => <Link key={key} to={`/rfqs/${rfq.id}/${key}`}><span className="step-number">{['documents', 'extracted-data', 'gaps', 'conflicts'].indexOf(key) + 1}</span>{text}<ArrowRight size={15} /></Link>)}</div>
    </section>
    <section className="panel"><div className="section-title"><div><h2>RFQ details</h2><p>Current record values.</p></div></div>
      <dl className="detail-list"><dt>Customer RFQ reference</dt><dd>{rfq.customer_rfq_reference ?? rfq.customer_reference ?? '—'}</dd><dt>Received</dt><dd>{formatDate(rfq.received_at ?? rfq.received_date)}</dd><dt>Priority</dt><dd>{rfq.priority ?? '—'}</dd><dt>Parts</dt><dd>{rfq.parts_count ?? '—'}</dd><dt>Last updated</dt><dd>{formatDate(rfq.updated_at)}</dd></dl>
    </section>
    <section className="panel"><div className="section-title"><div><h2>Review principles</h2><p>Human decisions remain in control.</p></div></div><ul className="plain-list"><li>Extracted values stay unconfirmed until reviewed.</li><li>Conflicts are shown with their sources; no silent precedence.</li><li>Historical prices are references only and are never copied into a quote.</li></ul></section>
  </div>
}

type DocumentRecord = {
  id: string
  filename?: string
  original_filename?: string
  name?: string
  status?: string
  processing_status?: string
  extraction_warning?: string
  uploaded_at?: string
  created_at?: string
  size_bytes?: number
  parent_document_name?: string
  attachment_report?: Array<{ filename: string; mime_type: string; status: string; reason?: string | null }>
}

function DocumentsPanel({ rfqId }: { rfqId: string }) {
  const queryClient = useQueryClient()
  const query = useResource<DocumentRecord[] | PageResult<DocumentRecord>>(['rfq', rfqId, 'documents'], `/rfqs/${encodeURIComponent(rfqId)}/documents`)
  const uploadRef = useRef<HTMLInputElement>(null)
  const [uploadError, setUploadError] = useState('')
  const upload = useMutation({
    mutationFn: (files: FileList) => {
      const formData = new FormData()
      Array.from(files).forEach((file) => formData.append('files', file))
      return api.post(`/rfqs/${encodeURIComponent(rfqId)}/documents`, formData)
    },
    onSuccess: async () => {
      setUploadError('')
      await queryClient.invalidateQueries({ queryKey: ['rfq', rfqId, 'documents'] })
    },
    onError: (error) => setUploadError(queryErrorMessage(error)),
  })
  return <section className="panel">
    <div className="section-title"><div><h2>Source documents</h2><p>Originals are retained by the service; downloads require authorisation.</p></div><><Button variant="secondary" onClick={() => uploadRef.current?.click()}><Upload size={15} /> Add files</Button><input ref={uploadRef} className="visually-hidden" type="file" multiple accept=".pdf,.xlsx,.csv,.eml,.png,.jpg,.jpeg,.tif,.tiff" onChange={(event) => event.target.files && upload.mutate(event.target.files)} /></></div>
    {upload.isPending && <div className="inline-progress"><LoaderCircle className="spin" size={14} /> Uploading and queueing files…</div>}
    {uploadError && <div className="form-alert">{uploadError}</div>}
    <DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
      {asPage(query.data).items.length ? <><p className="field-help">Supported formats: PDF, XLSX, CSV, EML, and common images. EML attachments are extracted when supported; skipped or unreadable attachments are reported on the parent email. MSG parsing and OCR are not available; scanned or unreadable files require manual review.</p>
        <div className="table-scroll"><table><thead><tr><th>File</th><th>Processing</th><th>Uploaded</th><th>Size</th><th>Actions</th></tr></thead><tbody>
          {asPage(query.data).items.map((document) => <tr key={document.id}><td><span className="file-name"><FileText size={16} />{document.original_filename ?? document.filename ?? document.name ?? 'Source document'}</span>{document.parent_document_name && <small className="sub-cell">Attachment from {document.parent_document_name}</small>}{document.extraction_warning && <small className="sub-cell">{document.extraction_warning}</small>}{document.attachment_report?.map((attachment, index) => <small className="sub-cell" key={`${attachment.filename}-${index}`}>Attachment {attachment.filename} ({attachment.mime_type}): {attachment.status === 'extracted' ? 'extracted as a child source document' : `not processed — ${attachment.reason ?? 'unknown reason'}`}</small>)}</td><td><StatusBadge value={document.processing_status ?? document.status} /></td><td>{formatDate(document.uploaded_at ?? document.created_at)}</td><td>{document.size_bytes ? `${(document.size_bytes / 1024).toFixed(0)} KB` : '—'}</td><td><button className="text-button" onClick={() => void downloadFile(`/documents/${encodeURIComponent(document.id)}/download`, document.original_filename ?? document.filename ?? 'source-file').catch((error) => setUploadError(queryErrorMessage(error)))}><Download size={14} /> Download</button>{['needs_attention', 'failed'].includes(document.processing_status ?? '') && <button className="text-button" onClick={async () => { const reason = window.prompt('Describe the manual review performed:'); if (!reason?.trim()) return; try { await api.post(`/documents/${encodeURIComponent(document.id)}/manual-review`, { reason }); await queryClient.invalidateQueries({ queryKey: ['rfq', rfqId, 'documents'] }); await queryClient.invalidateQueries({ queryKey: ['rfq', rfqId, 'readiness'] }) } catch (error) { setUploadError(queryErrorMessage(error)) } }}>Mark reviewed</button>}</td></tr>)}
        </tbody></table></div></> : <EmptyState title="No source documents" detail="Add email, drawings, spreadsheets, specifications or images to start processing." action={<Button onClick={() => uploadRef.current?.click()}><Upload size={15} /> Upload files</Button>} />}
    </DataState>
  </section>
}

async function downloadFile(path: string, filename: string) {
  const backendBase = (import.meta.env.VITE_API_BASE_URL ?? 'https://the-software.onrender.com/api/v1').replace(/\/$/, '')

  let requestUrl = path
  if (path.startsWith('/api/v1')) {
    requestUrl = path.replace('/api/v1', backendBase)
  }
  else if (!/^https?:\/\//i.test(path)) {
    requestUrl = `${backendBase}${path.startsWith('/') ? path : `/${path}`}`
  }

  const response = await fetch(requestUrl, {
    credentials: 'include',
    headers: getAccessToken() ? { Authorization: `Bearer ${getAccessToken()}` } : undefined,
  })
  if (!response.ok) throw new ApiError({ status: response.status, message: `Download failed (${response.status}).` })
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function EvidenceView({ evidence }: { evidence?: Evidence | Evidence[] }) {
  const [view, setView] = useState<Evidence | null>(null)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [loadingPreview, setLoadingPreview] = useState(false)
  const [previewError, setPreviewError] = useState('')
  const entries = Array.isArray(evidence) ? evidence : evidence ? [evidence] : []
  if (!entries.length) return <span className="muted">No evidence attached</span>
  const closePreview = () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl)
    setPreviewUrl(null)
    setPreviewError('')
    setView(null)
  }
  const openSource = async (item: Evidence) => {
    if (!item.document_id) return
    setView(item)
    setLoadingPreview(true)
    setPreviewError('')
    try {
      const base = (import.meta.env.VITE_API_BASE_URL ?? '/api/v1').replace(/\/$/, '')
      const token = getAccessToken()
      const response = await fetch(`${base}/documents/${encodeURIComponent(item.document_id)}/preview`, {
        credentials: 'include',
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      })
      if (!response.ok) throw new ApiError({ status: response.status, message: `Source preview failed (${response.status}).` })
      setPreviewUrl(URL.createObjectURL(await response.blob()))
    } catch (error) {
      setPreviewError(queryErrorMessage(error))
    } finally {
      setLoadingPreview(false)
    }
  }
  return <div className="evidence-stack">{entries.map((item, index) => <div key={`${item.document_id ?? item.document_name}-${index}`} className="evidence-item">
    <div className="evidence-meta"><strong>{item.document_name ?? 'Source document'}</strong>{item.page ? <span>Page {item.page}</span> : null}{item.sheet ? <span>{item.sheet}{item.cell ? ` · ${item.cell}` : ''}</span> : null}
      {item.document_id && <button className="text-button" onClick={() => void openSource(item)}>View source</button>}</div>
    {item.excerpt && <blockquote>{item.excerpt}</blockquote>}
  </div>)}
    {view && <div className="modal-backdrop" role="presentation" onClick={(event) => event.target === event.currentTarget && closePreview()}><section className="modal source-modal" role="dialog" aria-modal="true" aria-labelledby="source-title">
      <div className="modal-heading"><div><h2 id="source-title">{view.document_name ?? 'Source evidence'}</h2><p>{view.page ? `Page ${view.page}` : view.sheet ? `${view.sheet} ${view.cell ?? ''}` : view.region ?? ''}</p></div><button className="icon-button" aria-label="Close" onClick={closePreview}><X size={18} /></button></div>
      {view.excerpt && <blockquote className="source-excerpt">{view.excerpt}</blockquote>}
      <div className="source-frame">{loadingPreview ? <LoadingState label="Loading authorised source…" /> : previewError ? <div className="source-error">{previewError}</div> : previewUrl && <iframe title="Authorised source document" src={`${previewUrl}${view.page ? `#page=${view.page}` : ''}`} />}</div>
      <p className="field-help">Evidence location: {view.region ?? view.cell ?? (view.page ? `page ${view.page}` : 'source document')}. Exact positioning depends on document type and backend viewer support.</p>
    </section></div>}
  </div>
}

function FindingActions({ finding, rfqId, resource, choices = ['confirm', 'edit', 'reject'] }: {
  finding: Finding; rfqId: string; resource: 'fields' | 'gaps' | 'conflicts' | 'flags'; choices?: string[]
}) {
  const queryClient = useQueryClient()
  const [action, setAction] = useState('')
  const [value, setValue] = useState(String(finding.value ?? finding.chosen_value ?? ''))
  const [reason, setReason] = useState('')
  const [errorText, setErrorText] = useState('')
  const save = useMutation({
    mutationFn: () => api.post(`/review/${resource}/${encodeURIComponent(finding.id)}/decision`, {
      action,
      value: action === 'edit' || action === 'resolve' ? value : undefined,
      chosen_value: resource === 'conflicts' ? value : undefined,
      caveat: action === 'caveat' ? reason.trim() : undefined,
      reason: reason.trim() || undefined,
    }),
    onSuccess: async () => {
      setAction('')
      setErrorText('')
      await queryClient.invalidateQueries({ queryKey: ['rfq', rfqId] })
      await queryClient.invalidateQueries({ queryKey: ['rfq', rfqId, 'readiness'] })
      await queryClient.invalidateQueries({ queryKey: ['rfq', rfqId] })
      await queryClient.invalidateQueries({ queryKey: ['findings', rfqId] })
    },
    onError: (error) => setErrorText(queryErrorMessage(error)),
  })
  const requiredReason = ['reject', 'dismiss', 'resolve', 'caveat'].includes(action)
  return <div className="finding-actions">
    {!action ? choices.map((choice) => <Button key={choice} variant={choice === 'reject' || choice === 'dismiss' ? 'quiet' : 'secondary'} className="small-button" onClick={() => setAction(choice)}>{choice === 'confirm' ? <Check size={13} /> : null}{choice}</Button>) : <div className="inline-review-form">
      {action === 'edit' || action === 'resolve' ? <label>Value<input value={value} onChange={(event) => setValue(event.target.value)} /></label> : null}
      <label>{action === 'caveat' ? 'Caveat (required)' : requiredReason ? 'Reason (required)' : 'Reason (optional)'}<input value={reason} onChange={(event) => setReason(event.target.value)} placeholder={action === 'caveat' ? 'Record estimator caveat' : 'Record the review reason'} /></label>
      {errorText && <small className="field-error">{errorText}</small>}
      <Button className="small-button" disabled={save.isPending || (requiredReason && !reason.trim())} onClick={() => save.mutate()}>{save.isPending ? 'Saving…' : 'Save decision'}</Button>
      <Button variant="quiet" className="small-button" onClick={() => setAction('')}>Cancel</Button>
    </div>}
  </div>
}

function ExtractionPanel({ rfqId }: { rfqId: string }) {
  const query = useResource<Finding[] | PageResult<Finding>>(['findings', rfqId, 'fields'], `/rfqs/${encodeURIComponent(rfqId)}/extractions`)
  const fields = asPage(query.data).items
  return <section className="panel">
    <div className="section-title"><div><h2>Candidate fields</h2><p>Extracted values are suggestions only. Confirm or edit against the source before use.</p></div><span className="count-pill">{fields.length} fields</span></div>
    <DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
      {fields.length ? <div className="table-scroll"><table className="review-table"><thead><tr><th>Part / field</th><th>Candidate value</th><th>Confidence</th><th>Source evidence</th><th>Review state</th><th>Decision</th></tr></thead><tbody>
        {fields.map((field) => <tr key={field.id}><td><strong>{field.field_name ?? field.name ?? 'Field'}</strong><small className="sub-cell">{field.part_number ?? 'RFQ-level field'}</small></td>
          <td>{field.candidates?.length ? field.candidates.map((candidate, i) => <div key={i} className="candidate-line"><strong>{candidate.value ?? 'Not found'}</strong>{candidate.confidence != null && <small>{Math.round(candidate.confidence * (candidate.confidence <= 1 ? 100 : 1))}%</small>}</div>) : field.value ?? <span className="muted">Not found</span>}</td>
          <td>{field.confidence != null ? `${Math.round(field.confidence * (field.confidence <= 1 ? 100 : 1))}%` : '—'}</td>
          <td><EvidenceView evidence={field.evidence ?? field.candidates?.map((candidate) => candidate.evidence).filter((item): item is Evidence => Boolean(item))} /></td>
          <td><StatusBadge value={field.status ?? 'unconfirmed'} /></td><td><FindingActions finding={field} rfqId={rfqId} resource="fields" /></td>
        </tr>)}
      </tbody></table></div> : <EmptyState title="No extracted fields yet" detail="Fields appear after source documents finish processing. Unknown values stay blank; the system does not guess." />}
    </DataState>
    <div className="review-legend"><span><i className="legend-dot dot-green" /> Confirmed</span><span><i className="legend-dot dot-amber" /> Needs review</span><span><i className="legend-dot dot-grey" /> Not found / unreadable</span></div>
  </section>
}

function GapsPanel({ rfqId }: { rfqId: string }) {
  const queryClient = useQueryClient()
  const query = useResource<Finding[] | PageResult<Finding>>(['findings', rfqId, 'gaps'], `/rfqs/${encodeURIComponent(rfqId)}/gaps`)
  const draftQuery = useResource<{ subject?: string; body?: string; text?: string }>(['rfq', rfqId, 'clarification'], `/rfqs/${encodeURIComponent(rfqId)}/clarification-draft`)
  const [draft, setDraft] = useState('')
  const [draftReady, setDraftReady] = useState(false)
  const [errorText, setErrorText] = useState('')
  const gaps = asPage(query.data).items
  const currentDraft = draftReady ? draft : draftQuery.data?.body ?? draftQuery.data?.text ?? ''
  const saveDraft = useMutation({
    mutationFn: () => api.put(`/rfqs/${encodeURIComponent(rfqId)}/clarification-draft`, { body: currentDraft }),
    onSuccess: async () => { setErrorText(''); await queryClient.invalidateQueries({ queryKey: ['rfq', rfqId, 'clarification'] }) },
    onError: (error) => setErrorText(queryErrorMessage(error)),
  })
  const [naGap, setNaGap] = useState('')
  const [naReason, setNaReason] = useState('')
  const naMutation = useMutation({
    mutationFn: () => api.post(`/review/gaps/${encodeURIComponent(naGap)}/not-applicable`, { reason: naReason }),
    onSuccess: async () => { setNaGap(''); setNaReason(''); await queryClient.invalidateQueries({ queryKey: ['findings', rfqId, 'gaps'] }) },
    onError: (error) => setErrorText(queryErrorMessage(error)),
  })
  const completeDraft = useMutation({
    mutationFn: () => api.get<{ subject?: string; body?: string; text?: string }>(`/rfqs/${encodeURIComponent(rfqId)}/clarification-draft`),
    onSuccess: (data) => { setDraft(data.body ?? data.text ?? ''); setDraftReady(true) },
    onError: (error) => setErrorText(queryErrorMessage(error)),
  })
  const copyDraft = async () => {
    try { await navigator.clipboard.writeText(currentDraft); setErrorText('') } catch { setErrorText('Clipboard access was denied by the browser.') }
  }
  const downloadDraft = () => {
    const blob = new Blob([currentDraft], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url; anchor.download = `rfq-${rfqId}-clarification.txt`; anchor.click(); URL.revokeObjectURL(url)
  }
  return <div className="review-layout">
    <section className="panel">
      <div className="section-title"><div><h2>Missing requirements</h2><p>Required and conditional items are determined by your process checklist.</p></div><span className="count-pill">{gaps.length} findings</span></div>
      <DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
        {gaps.length ? <div className="finding-list">{gaps.map((gap) => <article key={gap.id} className="finding-card">
          <div className="finding-card-heading"><div><strong>{gap.name ?? gap.field_name ?? 'Requirement'}</strong><small>{gap.part_number ? `Part ${gap.part_number} · ` : ''}{gap.category ?? 'Checklist item'}</small></div><div className="inline-badges"><StatusBadge value={gap.severity} /><StatusBadge value={gap.status ?? 'needs_review'} /></div></div>
          <p>{gap.explanation ?? gap.reason ?? 'The requirement needs estimator review.'}</p><EvidenceView evidence={gap.evidence} />
          {gap.status !== 'resolved' && <div className="finding-action-row"><FindingActions finding={gap} rfqId={rfqId} resource="gaps" choices={['resolve']} /><Button variant="quiet" className="small-button" onClick={() => { setNaGap(gap.id); setNaReason('') }}>Not applicable</Button></div>}
          {naGap === gap.id && <div className="inline-review-form"><label>Reason required<input value={naReason} onChange={(event) => setNaReason(event.target.value)} /></label><Button className="small-button" disabled={!naReason.trim() || naMutation.isPending} onClick={() => naMutation.mutate()}>Save N/A</Button><Button variant="quiet" className="small-button" onClick={() => setNaGap('')}>Cancel</Button></div>}
        </article>)}</div> : <EmptyState title="No gaps reported" detail="The checklist did not report missing information for this RFQ." />}
      </DataState>
    </section>
    <section className="panel clarification-panel">
      <div className="section-title"><div><h2>Clarification draft</h2><p>Editable only. The application never sends email.</p></div></div>
      {draftQuery.isLoading ? <LoadingState label="Loading draft…" /> : draftQuery.error ? <ErrorState error={draftQuery.error} onRetry={() => void draftQuery.refetch()} /> :
        <textarea rows={14} aria-label="Clarification email draft" value={currentDraft} onFocus={() => { if (!draftReady) { setDraft(draftQuery.data?.body ?? draftQuery.data?.text ?? ''); setDraftReady(true) } }} onChange={(event) => { setDraft(event.target.value); setDraftReady(true) }} placeholder="Generate a clarification draft from unresolved gaps, then edit it here." />}
      {errorText && <div className="form-alert">{errorText}</div>}
      <div className="form-actions wrap-actions"><Button variant="secondary" disabled={completeDraft.isPending} onClick={() => completeDraft.mutate()}>{completeDraft.isPending ? 'Generating…' : 'Refresh draft'}</Button><Button variant="secondary" disabled={!currentDraft} onClick={() => void copyDraft()}><Clipboard size={14} /> Copy</Button><Button variant="secondary" disabled={!currentDraft} onClick={downloadDraft}><Download size={14} /> Download</Button><Button disabled={!draftReady || saveDraft.isPending} onClick={() => saveDraft.mutate()}>{saveDraft.isPending ? 'Saving…' : 'Save draft'}</Button></div>
    </section>
  </div>
}

function ConflictsPanel({ rfqId }: { rfqId: string }) {
  const query = useResource<Finding[] | PageResult<Finding>>(['findings', rfqId, 'conflicts'], `/rfqs/${encodeURIComponent(rfqId)}/conflicts`)
  const conflicts = asPage(query.data).items
  const critical = conflicts.filter((item) => item.severity === 'critical' && item.status !== 'resolved').length
  return <section className="panel">
    <div className="section-title"><div><h2>Cross-document conflicts</h2><p>Compare original values and sources. Resolve conflicts with a chosen value and reason.</p></div><span className="count-pill">{conflicts.length} findings</span></div>
    {critical > 0 && <div className="blocking-banner"><CircleHelp size={16} /><div><strong>{critical} unresolved critical conflict{critical === 1 ? '' : 's'}.</strong><span>Ready status remains controlled by the backend.</span></div></div>}
    <DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
      {conflicts.length ? <div className="finding-list">{conflicts.map((item) => <article className="finding-card" key={item.id}>
        <div className="finding-card-heading"><div><strong>{item.field_name ?? item.name ?? 'Conflicting field'}</strong><small>{item.part_number ? `Part ${item.part_number}` : 'RFQ-level'} · Normalised values are shown only when provided by the service.</small></div><div className="inline-badges"><StatusBadge value={item.severity} /><StatusBadge value={item.status} /></div></div>
        <div className="conflict-values">{(item.candidates ?? []).map((candidate, index) => <div key={index}><small>Source {index + 1}</small><strong>{candidate.value ?? '—'}</strong><EvidenceView evidence={candidate.evidence} /></div>)}</div>
        {item.status !== 'resolved' && <FindingActions finding={item} rfqId={rfqId} resource="conflicts" choices={['resolve']} />}
        {item.reason && <p className="decision-reason"><strong>Resolution reason:</strong> {item.reason}</p>}
      </article>)}</div> : <EmptyState title="No conflicts reported" detail="Conflicts found across the available RFQ sources will be listed here." />}
    </DataState>
  </section>
}

function FlagsPanel({ rfqId }: { rfqId: string }) {
  const query = useResource<Finding[] | PageResult<Finding>>(['findings', rfqId, 'flags'], `/rfqs/${encodeURIComponent(rfqId)}/flags`)
  const flags = asPage(query.data).items
  const categories = useMemo(() => [...new Set(flags.map((flag) => flag.category ?? 'Other'))], [flags])
  return <section className="panel">
    <div className="section-title"><div><h2>Cost &amp; special requirements</h2><p>Source-linked requirements that may affect process, quality or delivery. No price is calculated.</p></div><span className="count-pill">{flags.length} flags</span></div>
    <DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
      {flags.length ? categories.map((category) => <section key={category} className="flag-group"><h3>{category}</h3><div className="finding-list">{flags.filter((flag) => (flag.category ?? 'Other') === category).map((flag) => <article className="finding-card" key={flag.id}>
        <div className="finding-card-heading"><div><strong>{flag.name ?? flag.field_name ?? category}</strong><small>{flag.explanation ?? flag.reason ?? 'Review the source requirement and assess its applicability.'}</small></div><div className="inline-badges"><StatusBadge value={flag.severity} /><StatusBadge value={flag.status} /></div></div>
        <EvidenceView evidence={flag.evidences ?? flag.evidence} />{flag.status !== 'confirmed' && flag.status !== 'dismissed' && <FindingActions finding={flag} rfqId={rfqId} resource="flags" choices={['confirm', 'dismiss', 'caveat']} />}
      </article>)}</div></section>) : <EmptyState title="No requirement flags" detail="Source-linked cost, process, quality and delivery flags will appear here." />}
    </DataState>
    <div className="note-banner">Historical prices and these flags are references for human review, not a quotation recommendation.</div>
  </section>
}

type RevisionLabel = {
  id?: string
  part_number?: string
  label?: string
  namespace?: string
  status?: string
}
type Revision = {
  id: string
  label?: string
  revision?: string
  document_name?: string
  status?: string
  revision_labels?: RevisionLabel[]
}
type Comparison = { id: string; status?: string; warning?: string; changes?: Finding[]; report_url?: string }

function RevisionsPanel({ rfqId }: { rfqId: string }) {
  const queryClient = useQueryClient()
  const revisionsQuery = useResource<Revision[] | PageResult<Revision>>(['rfq', rfqId, 'revisions'], `/rfqs/${encodeURIComponent(rfqId)}/revisions`)
  const comparisonQuery = useResource<Comparison[] | PageResult<Comparison>>(['rfq', rfqId, 'comparisons'], `/rfqs/${encodeURIComponent(rfqId)}/revision-comparisons`)
  const revisions = asPage(revisionsQuery.data).items
  const [left, setLeft] = useState('')
  const [right, setRight] = useState('')
  const [errorText, setErrorText] = useState('')
  const [designationReasons, setDesignationReasons] = useState<Record<string, string>>({})
  const designate = useMutation({
    mutationFn: ({ revisionId, reason }: { revisionId: string; reason: string }) =>
      api.post(`/rfqs/${encodeURIComponent(rfqId)}/revisions/${encodeURIComponent(revisionId)}/designate-current`, { reason }),
    onSuccess: async (_result, variables) => {
      setDesignationReasons((current) => ({ ...current, [variables.revisionId]: '' }))
      setErrorText('')
      await queryClient.invalidateQueries({ queryKey: ['rfq', rfqId, 'revisions'] })
      await queryClient.invalidateQueries({ queryKey: ['findings', rfqId] })
      await queryClient.invalidateQueries({ queryKey: ['rfq', rfqId, 'readiness'] })
    },
    onError: (error) => setErrorText(queryErrorMessage(error)),
  })
  const compare = useMutation({
    mutationFn: () => api.post(`/rfqs/${encodeURIComponent(rfqId)}/revision-comparisons`, { from_revision_id: left, to_revision_id: right }),
    onSuccess: async () => { setErrorText(''); await queryClient.invalidateQueries({ queryKey: ['rfq', rfqId, 'comparisons'] }) },
    onError: (error) => setErrorText(queryErrorMessage(error)),
  })
  const comparisons = asPage(comparisonQuery.data).items
  return <div className="stack">
    <section className="panel"><div className="section-title"><div><h2>Compare drawing revisions</h2><p>PDF text and visual comparison are supported only as configured by the service. Review alignment warnings.</p></div></div>
      <DataState isLoading={revisionsQuery.isLoading} error={revisionsQuery.error} retry={() => void revisionsQuery.refetch()}>
        {revisions.length ? <>
          <div className="finding-list">
            {revisions.flatMap((revision) => (revision.revision_labels ?? [])
              .filter((label) => label.namespace === 'drawing')
              .map((label) => ({ revision, label })))
              .map(({ revision, label }) => {
                const revisionId = label.id
                const reason = revisionId ? designationReasons[revisionId] ?? '' : ''
                return <article className="finding-card" key={revisionId ?? `${revision.id}-${label.label}`}>
                  <div className="finding-card-heading">
                    <div><strong>{label.part_number ? `Part ${label.part_number} · ` : ''}Revision {label.label ?? 'unknown'}</strong><small>{revision.document_name}</small></div>
                    <StatusBadge value={label.status ?? 'undesignated'} />
                  </div>
                  {label.status !== 'current' && revisionId && label.status !== 'instruction' && <div className="inline-review-form">
                    <label>Reason for current designation<input value={reason} onChange={(event) => setDesignationReasons((current) => ({ ...current, [revisionId]: event.target.value }))} /></label>
                    <Button className="small-button" disabled={!reason.trim() || designate.isPending} onClick={() => designate.mutate({ revisionId, reason: reason.trim() })}>{designate.isPending ? 'Saving…' : 'Designate as current'}</Button>
                  </div>}
                </article>
              })}
          </div>
          <p className="field-help">Only a drawing explicitly designated by an estimator is treated as current. Designation requires a reason and is audited; unselected drawings remain historical or unconfirmed.</p>
          {revisions.length >= 2 ? <div className="compare-controls">
            <label>From revision<select value={left} onChange={(event) => setLeft(event.target.value)}><option value="">Select source</option>{revisions.map((revision) => <option key={revision.id} value={revision.id}>{revision.revision ?? revision.label ?? revision.document_name ?? revision.id}</option>)}</select></label>
            <ArrowRight size={17} />
            <label>To revision<select value={right} onChange={(event) => setRight(event.target.value)}><option value="">Select target</option>{revisions.map((revision) => <option key={revision.id} value={revision.id} disabled={revision.id === left}>{revision.revision ?? revision.label ?? revision.document_name ?? revision.id}</option>)}</select></label>
            <Button disabled={!left || !right || left === right || compare.isPending} onClick={() => compare.mutate()}>{compare.isPending ? 'Comparing…' : 'Compare revisions'}</Button>
          </div> : <EmptyState title="One revision available" detail="Upload another drawing revision to compare documents." />}
        </> : <EmptyState title="No drawing revisions" detail="Upload a drawing PDF to designate its current revision or compare it with a later drawing." />}
      </DataState>
      {errorText && <div className="form-alert">{errorText}</div>}
      <DataState isLoading={comparisonQuery.isLoading} error={comparisonQuery.error} retry={() => void comparisonQuery.refetch()}>
        {comparisons.length > 0 && <div className="comparison-list">{comparisons.map((comparison) => <article className="finding-card" key={comparison.id}><div className="finding-card-heading"><strong>Comparison {comparison.id}</strong><StatusBadge value={comparison.status} /></div>{comparison.warning && <div className="note-banner">{comparison.warning}</div>}
          {comparison.changes?.length ? <ul className="change-list">{comparison.changes.map((change) => <li key={change.id}><StatusBadge value={change.status ?? change.severity} /><strong>{change.name ?? change.field_name ?? 'Drawing change'}</strong><span>{change.explanation ?? change.reason}</span><EvidenceView evidence={change.evidence} /></li>)}</ul> : <p className="muted">No structured change records returned yet.</p>}
          {comparison.report_url && <button className="button button-secondary" onClick={() => void downloadFile(comparison.report_url!, `revision-comparison-${comparison.id}.pdf`).catch((error) => setErrorText(queryErrorMessage(error)))}><Download size={14} /> Annotated report</button>}
        </article>)}</div>}
      </DataState>
    </section>
    <div className="note-banner">Scan rotation, scaling and page alignment may be uncertain. Low-quality scans need manual review; dimensional interpretation and CAD geometry are out of scope.</div>
  </div>
}

function SimilarPanel({ rfqId }: { rfqId: string }) {
  const query = useResource<Finding[] | PageResult<Finding>>(['rfq', rfqId, 'similar'], `/rfqs/${encodeURIComponent(rfqId)}/similar-quotes`)
  const matches = asPage(query.data).items
  return <section className="panel">
    <div className="section-title"><div><h2>Historical quote matches</h2><p>Organisation-owned records ranked by similarity. Recorded prices are historical, not recommendations.</p></div><Link className="button button-secondary" to="/history"><FilePlus2 size={15} /> Import history</Link></div>
    <DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
      {matches.length ? <div className="table-scroll"><table><thead><tr><th>Historical reference</th><th>Customer</th><th>Part / description</th><th>Quantity</th><th>Recorded price</th><th>Match reasons</th></tr></thead><tbody>{matches.map((match) => <tr key={match.id}>
        <td>{match.name ?? match.field_name ?? match.id}<small className="sub-cell">{formatDate(typeof match.value === 'string' ? match.value : undefined)}</small></td><td>{match.category ?? '—'}</td><td>{match.part_number ?? match.explanation ?? '—'}</td><td>{match.candidates?.[0]?.value ?? '—'}</td><td>{match.chosen_value ?? '—'} <small className="sub-cell">historical</small></td><td>{match.reason ?? match.status ?? '—'}</td>
      </tr>)}</tbody></table></div> : <EmptyState title="No reliable matches" detail="No historical quote matches were returned. Import organisation-owned quote history to enable search." />}
    </DataState>
    <div className="note-banner">Prices may be stale. Review original records and assumptions independently. There is no action to copy a historical price into a new quote.</div>
  </section>
}

function RfqActivityPanel({ rfqId }: { rfqId: string }) {
  const query = useResource<Array<{ id: string; actor?: string; action?: string; target?: string; reason?: string; created_at?: string }>>(['rfq', rfqId, 'audit'], `/rfqs/${encodeURIComponent(rfqId)}/audit`)
  return <section className="panel"><div className="section-title"><div><h2>Activity &amp; audit</h2><p>Read-only record of actions on this RFQ.</p></div></div>
    <DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
      {query.data?.length ? <div className="activity-list">{query.data.map((event) => <div key={event.id} className="activity-row"><span className="activity-mark"><Check size={13} /></span><div><strong>{event.action ?? 'Action recorded'}</strong><p>{event.actor ?? 'User'}{event.target ? ` · ${event.target}` : ''}{event.reason ? ` · ${event.reason}` : ''}</p></div><time>{formatDate(event.created_at)}</time></div>)}</div> : <EmptyState title="No audit events" detail="Actions will be recorded here as this RFQ is reviewed." />}
    </DataState>
  </section>
}

const customerSchema = z.object({
  name: z.string().trim().min(1, 'Customer name is required.'),
  code: z.string().optional(),
  email: z.string().email('Enter a valid email address.').or(z.literal('')).optional(),
  phone: z.string().optional(),
})

export function CustomersPage() {
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [editing, setEditing] = useState<Customer | null>(null)
  const [showForm, setShowForm] = useState(false)
  const query = useResource<Customer[] | PageResult<Customer>>(['customers', search], `/customers?page=1&page_size=100${search ? `&search=${encodeURIComponent(search)}` : ''}`)
  const form = useForm<z.infer<typeof customerSchema>>({ resolver: zodResolver(customerSchema) })
  const save = useMutation({
    mutationFn: (values: z.infer<typeof customerSchema>) => {
      const payload = {
        ...values,
        code: values.code?.trim() || null,
        email: values.email?.trim() || null,
        phone: values.phone?.trim() || null,
      }
      return editing
        ? api.patch(`/customers/${encodeURIComponent(editing.id)}`, payload)
        : api.post('/customers', payload)
    },
    onSuccess: async () => {
      setShowForm(false); setEditing(null); form.reset()
      await queryClient.invalidateQueries({ queryKey: ['customers'] })
    },
  })
  const openNew = () => { setEditing(null); form.reset(); setShowForm(true) }
  const openEdit = (customer: Customer) => {
    setEditing(customer); form.reset({ name: customer.name, code: customer.code, email: customer.email, phone: customer.phone }); setShowForm(true)
  }
  return <div className="page">
    <PageHeading title="Customers" description="Manage customer records and find their associated RFQs." actions={<Button onClick={openNew}><Plus size={15} /> Add customer</Button>} />
    <section className="panel">
      <div className="filter-bar"><label className="search-field"><Search size={16} /><input placeholder="Search customers" value={search} onChange={(event) => setSearch(event.target.value)} /></label></div>
      <DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
        {asPage(query.data).items.length ? <div className="table-scroll"><table><thead><tr><th>Customer</th><th>Code</th><th>Email</th><th>Phone</th><th>Updated</th><th>Actions</th></tr></thead><tbody>
          {asPage(query.data).items.map((customer) => <tr key={customer.id}><td><strong>{customer.name}</strong></td><td>{customer.code ?? '—'}</td><td>{customer.email ?? '—'}</td><td>{customer.phone ?? '—'}</td><td>{formatDate(customer.updated_at)}</td><td><button className="text-button" onClick={() => openEdit(customer)}>Edit</button> <Link className="text-link" to={`/rfqs?customer_id=${encodeURIComponent(customer.id)}`}>RFQs</Link></td></tr>)}
        </tbody></table></div> : <EmptyState title="No customers found" detail={search ? 'Try another search.' : 'Add a customer to associate with incoming RFQs.'} action={<Button onClick={openNew}><Plus size={15} /> Add customer</Button>} />}
      </DataState>
    </section>
    {showForm && <div className="modal-backdrop" role="presentation" onClick={(event) => event.target === event.currentTarget && setShowForm(false)}><section className="modal" role="dialog" aria-modal="true" aria-labelledby="customer-title">
      <div className="modal-heading"><div><h2 id="customer-title">{editing ? 'Edit customer' : 'Add customer'}</h2><p>Customer information is visible only to this organisation.</p></div><button className="icon-button" aria-label="Close dialog" onClick={() => setShowForm(false)}><X size={18} /></button></div>
      {save.error && <ErrorState error={save.error} />}
      <form className="form-stack" onSubmit={form.handleSubmit((values) => save.mutate(values))}>
        <label>Customer name<input {...form.register('name')} /></label>{form.formState.errors.name && <small className="field-error">{form.formState.errors.name.message}</small>}
        <label>Customer code<input {...form.register('code')} /></label>
        <label>Email<input type="email" {...form.register('email')} /></label>{form.formState.errors.email && <small className="field-error">{form.formState.errors.email.message}</small>}
        <label>Phone<input {...form.register('phone')} /></label>
        <div className="form-actions"><Button type="button" variant="secondary" onClick={() => setShowForm(false)}>Cancel</Button><Button type="submit" disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save customer'}</Button></div>
      </form>
    </section></div>}
  </div>
}

type ImportPreview = {
  id: string
  columns?: string[]
  rows?: Array<Record<string, unknown>>
  errors?: Array<{ row?: number; message?: string }>
  mappings?: Record<string, string>
  total_rows?: number
}

const quoteFields = ['quote_reference', 'quote_date', 'customer', 'part_number', 'description', 'material', 'process', 'quantity', 'recorded_price', 'currency', 'outcome', 'assumptions']

export function HistoryPage() {
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [mappings, setMappings] = useState<Record<string, string>>({})
  const [importError, setImportError] = useState('')
  const importRef = useRef<HTMLInputElement>(null)
  const searchQuery = useResource<Finding[] | PageResult<Finding>>(['quote-history', search], `/quote-history${search ? `?search=${encodeURIComponent(search)}` : '?page=1&page_size=50'}`)
  const previewMutation = useMutation({
    mutationFn: (file: File) => {
      const body = new FormData()
      body.append('file', file)
      return api.post<ImportPreview>('/quote-history/imports/preview', body)
    },
    onSuccess: (data) => {
      setImportError('')
      setPreview(data)
      setMappings(data.mappings ?? {})
    },
    onError: (error) => setImportError(queryErrorMessage(error)),
  })
  const confirmImport = useMutation({
    mutationFn: () => api.post(`/quote-history/imports/${encodeURIComponent(preview!.id)}/confirm`, { mappings }),
    onSuccess: async () => {
      setPreview(null); setSelectedFile(null); setImportError('')
      await queryClient.invalidateQueries({ queryKey: ['quote-history'] })
    },
    onError: (error) => setImportError(queryErrorMessage(error)),
  })
  const matches = asPage(searchQuery.data).items
  return <div className="page">
    <PageHeading title="Historical Quotes" description="Search organisation-owned records and import history. Prices remain historical references." actions={<Button onClick={() => importRef.current?.click()}><Upload size={15} /> Import history</Button>} />
    <input ref={importRef} className="visually-hidden" type="file" accept=".xlsx,.csv,.pdf" onChange={(event) => {
      const file = event.target.files?.[0]
      if (file) { setSelectedFile(file); previewMutation.mutate(file) }
      event.target.value = ''
    }} />
    {previewMutation.isPending && <div className="panel inline-progress"><LoaderCircle className="spin" size={15} /> Preparing import mapping preview…</div>}
    {importError && <div className="form-alert">{importError}</div>}
    <section className="panel">
      <div className="section-title"><div><h2>Search historical records</h2><p>Exact part, revision suffix and attribute matches are ranked by the service.</p></div></div>
      <form className="filter-bar" onSubmit={(event) => event.preventDefault()}><label className="search-field"><Search size={16} /><input placeholder="Part number, description or material" value={search} onChange={(event) => setSearch(event.target.value)} /></label></form>
      <DataState isLoading={searchQuery.isLoading} error={searchQuery.error} retry={() => void searchQuery.refetch()}>
        {matches.length ? <div className="table-scroll"><table><thead><tr><th>Reference / date</th><th>Customer</th><th>Part / description</th><th>Material / process</th><th>Quantity</th><th>Recorded price</th><th>Match reason</th></tr></thead><tbody>{matches.map((match) => <tr key={match.id}>
          <td>{match.name ?? match.field_name ?? match.id}<small className="sub-cell">{formatDate(typeof match.value === 'string' ? match.value : undefined)}</small></td>
          <td>{match.category ?? '—'}</td><td>{match.part_number ?? match.explanation ?? '—'}</td>
          <td>{match.reason ?? '—'}</td><td>{match.candidates?.[0]?.value ?? '—'}</td><td>{match.chosen_value ?? '—'} <small className="sub-cell">historical</small></td><td>{match.status ?? '—'}</td>
        </tr>)}</tbody></table></div> : <EmptyState title={search ? 'No reliable matches' : 'No quote history available'} detail={search ? 'The service did not return a reliable match for these terms.' : 'Import a customer-supplied XLSX, CSV or supported PDF history file.'} action={<Button variant="secondary" onClick={() => importRef.current?.click()}><Upload size={15} /> Import history</Button>} />}
      </DataState>
    </section>
    <div className="note-banner">Historical prices may be stale and are not recommendations. There is no action to copy a price into a new RFQ.</div>
    {preview && <div className="modal-backdrop" role="presentation" onClick={(event) => event.target === event.currentTarget && setPreview(null)}><section className="modal import-modal" role="dialog" aria-modal="true" aria-labelledby="import-title">
      <div className="modal-heading"><div><h2 id="import-title">Review import mapping</h2><p>{selectedFile?.name ?? 'Historical quote file'} · {preview.total_rows ?? preview.rows?.length ?? 0} rows</p></div><button className="icon-button" aria-label="Close dialog" onClick={() => setPreview(null)}><X size={18} /></button></div>
      <p className="field-help">Confirm which source column maps to each field. Row-level errors must be reviewed before import.</p>
      <div className="mapping-grid">{quoteFields.map((field) => <label key={field}>{field.replaceAll('_', ' ')}<select value={mappings[field] ?? ''} onChange={(event) => setMappings({ ...mappings, [field]: event.target.value })}><option value="">Not mapped</option>{(preview.columns ?? []).map((column) => <option key={column} value={column}>{column}</option>)}</select></label>)}</div>
      {preview.errors?.length ? <div className="import-errors"><strong>{preview.errors.length} row issues</strong>{preview.errors.slice(0, 5).map((error, index) => <p key={index}>Row {error.row ?? '—'}: {error.message ?? 'Invalid record'}</p>)}</div> : <div className="positive-note"><Check size={15} /> No row errors reported in preview.</div>}
      {preview.rows?.length ? <div className="table-scroll preview-table"><table><thead><tr>{preview.columns?.map((column) => <th key={column}>{column}</th>)}</tr></thead><tbody>{preview.rows.slice(0, 5).map((row, i) => <tr key={i}>{preview.columns?.map((column) => <td key={column}>{String(row[column] ?? '')}</td>)}</tr>)}</tbody></table></div> : null}
      {confirmImport.error && <ErrorState error={confirmImport.error} />}
      <div className="form-actions"><Button variant="secondary" onClick={() => setPreview(null)}>Cancel</Button><Button disabled={confirmImport.isPending || !quoteFields.some((field) => mappings[field])} onClick={() => confirmImport.mutate()}>{confirmImport.isPending ? 'Importing…' : 'Confirm import'}</Button></div>
    </section></div>}
  </div>
}

type ChecklistTemplate = { id: string; name?: string; process?: string; enabled?: boolean; item_count?: number }
type CostRule = { id: string; name?: string; category?: string; pattern?: string; severity?: string; enabled?: boolean }

export function ChecklistPage() {
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<'checklists' | 'rules'>('checklists')
  const [showCreate, setShowCreate] = useState(false)
  const [errorText, setErrorText] = useState('')
  const checklistQuery = useResource<ChecklistTemplate[] | PageResult<ChecklistTemplate>>(['checklists'], '/checklists')
  const rulesQuery = useResource<CostRule[] | PageResult<CostRule>>(['cost-rules'], '/cost-driver-rules')
  const [name, setName] = useState('')
  const [process, setProcess] = useState('sheet_metal')
  const [pattern, setPattern] = useState('')
  const [severity, setSeverity] = useState('warning')
  const [category, setCategory] = useState('tolerance')
  const expressionError = useMemo(() => {
    if (!pattern) return ''
    try { new RegExp(pattern, 'i'); return '' } catch { return 'Pattern is not a valid regular expression.' }
  }, [pattern])
  const createChecklist = useMutation({
    mutationFn: () => api.post('/checklists', { name, process, items: [] }),
    onSuccess: async () => { setShowCreate(false); setName(''); setErrorText(''); await queryClient.invalidateQueries({ queryKey: ['checklists'] }) },
    onError: (error) => setErrorText(queryErrorMessage(error)),
  })
  const createRule = useMutation({
    mutationFn: () => api.post('/cost-driver-rules', { name, category, pattern, severity, enabled: true }),
    onSuccess: async () => { setShowCreate(false); setName(''); setPattern(''); setErrorText(''); await queryClient.invalidateQueries({ queryKey: ['cost-rules'] }) },
    onError: (error) => setErrorText(queryErrorMessage(error)),
  })
  const checklists = asPage(checklistQuery.data).items
  const rules = asPage(rulesQuery.data).items
  const toggleEnabled = async (item: ChecklistTemplate | CostRule, endpoint: string) => {
    try {
      await api.patch(`${endpoint}/${encodeURIComponent(item.id)}`, { enabled: !item.enabled })
      await queryClient.invalidateQueries({ queryKey: [endpoint === '/checklists' ? 'checklists' : 'cost-rules'] })
    } catch (error) { setErrorText(queryErrorMessage(error)) }
  }
  return <div className="page">
    <PageHeading title="Checklists & Rules" description="Configure process-specific requirement checks and source-linked cost-driver patterns." actions={<Button onClick={() => { setName(''); setPattern(''); setErrorText(''); setShowCreate(true) }}><Plus size={15} /> Add {tab === 'checklists' ? 'checklist' : 'rule'}</Button>} />
    <div className="tabs"><button className={tab === 'checklists' ? 'tab tab-active' : 'tab'} onClick={() => setTab('checklists')}>Process checklists</button><button className={tab === 'rules' ? 'tab tab-active' : 'tab'} onClick={() => setTab('rules')}>Cost-driver rules</button></div>
    {errorText && <div className="form-alert">{errorText}</div>}
    {tab === 'checklists' ? <section className="panel"><div className="section-title"><div><h2>Checklist templates</h2><p>Required, conditional and optional requirements are evaluated by the service.</p></div></div>
      <DataState isLoading={checklistQuery.isLoading} error={checklistQuery.error} retry={() => void checklistQuery.refetch()}>
        {checklists.length ? <div className="table-scroll"><table><thead><tr><th>Template</th><th>Process</th><th>Checklist items</th><th>State</th><th>Actions</th></tr></thead><tbody>{checklists.map((item) => <tr key={item.id}><td><strong>{item.name ?? 'Checklist'}</strong></td><td>{item.process?.replaceAll('_', ' ') ?? '—'}</td><td>{item.item_count ?? '—'}</td><td><StatusBadge value={item.enabled ? 'enabled' : 'disabled'} /></td><td><button className="text-button" onClick={() => void toggleEnabled(item, '/checklists')}>{item.enabled ? 'Disable' : 'Enable'}</button> <Link className="text-link" to={`/checklists/${item.id}`}>Manage items</Link></td></tr>)}</tbody></table></div> : <EmptyState title="No checklists configured" detail="Create process checklists with the appropriate required and conditional items." />}
      </DataState>
    </section> : <section className="panel"><div className="section-title"><div><h2>Cost-driver rules</h2><p>Patterns are validated before submission. The backend remains authoritative for rule safety.</p></div></div>
      <DataState isLoading={rulesQuery.isLoading} error={rulesQuery.error} retry={() => void rulesQuery.refetch()}>
        {rules.length ? <div className="table-scroll"><table><thead><tr><th>Rule</th><th>Category</th><th>Pattern</th><th>Severity</th><th>State</th><th>Actions</th></tr></thead><tbody>{rules.map((item) => <tr key={item.id}><td><strong>{item.name ?? 'Rule'}</strong></td><td>{item.category ?? '—'}</td><td><code>{item.pattern ?? '—'}</code></td><td><StatusBadge value={item.severity} /></td><td><StatusBadge value={item.enabled ? 'enabled' : 'disabled'} /></td><td><button className="text-button" onClick={() => void toggleEnabled(item, '/cost-driver-rules')}>{item.enabled ? 'Disable' : 'Enable'}</button></td></tr>)}</tbody></table></div> : <EmptyState title="No rules configured" detail="Add deterministic patterns for certificates, inspection, tolerances, coatings, packing or delivery requirements." />}
      </DataState>
    </section>}
    {showCreate && <div className="modal-backdrop" role="presentation" onClick={(event) => event.target === event.currentTarget && setShowCreate(false)}><section className="modal" role="dialog" aria-modal="true" aria-labelledby="config-title">
      <div className="modal-heading"><div><h2 id="config-title">Add {tab === 'checklists' ? 'checklist template' : 'cost-driver rule'}</h2><p>Changes are persisted and should be audited by the service.</p></div><button className="icon-button" aria-label="Close dialog" onClick={() => setShowCreate(false)}><X size={18} /></button></div>
      <form className="form-stack" onSubmit={(event) => { event.preventDefault(); tab === 'checklists' ? createChecklist.mutate() : createRule.mutate() }}>
        <label>Name<input required value={name} onChange={(event) => setName(event.target.value)} /></label>
        {tab === 'checklists' ? <label>Process<select value={process} onChange={(event) => setProcess(event.target.value)}><option value="sheet_metal">Sheet metal</option><option value="machining">Machining</option><option value="turning">Turning</option><option value="enclosure">Enclosure</option></select></label> : <>
          <label>Category<select value={category} onChange={(event) => setCategory(event.target.value)}>{['tolerance', 'certificate', 'inspection', 'coating', 'packing', 'quantity_break', 'outside_processing', 'standards', 'delivery'].map((value) => <option key={value} value={value}>{value.replaceAll('_', ' ')}</option>)}</select></label>
          <label>Pattern<input required value={pattern} onChange={(event) => setPattern(event.target.value)} placeholder="e.g. material certificate" /></label>{expressionError && <small className="field-error">{expressionError}</small>}
          <label>Severity<select value={severity} onChange={(event) => setSeverity(event.target.value)}><option value="info">Info</option><option value="warning">Warning</option><option value="critical">Critical</option></select></label>
        </>}
        {errorText && <div className="form-alert">{errorText}</div>}
        <div className="form-actions"><Button type="button" variant="secondary" onClick={() => setShowCreate(false)}>Cancel</Button><Button type="submit" disabled={createChecklist.isPending || createRule.isPending || Boolean(expressionError)}>{createChecklist.isPending || createRule.isPending ? 'Saving…' : 'Save'}</Button></div>
      </form>
    </section></div>}
  </div>
}

type ChecklistItem = { id: string; name?: string; type?: string; requirement?: string; severity?: string; condition?: string; explanation?: string; enabled?: boolean }

export function ChecklistItemsPage() {
  const { templateId = '' } = useParams()
  const queryClient = useQueryClient()
  const templateQuery = useResource<ChecklistTemplate>(['checklist', templateId], `/checklists/${encodeURIComponent(templateId)}`)
  const itemsQuery = useResource<ChecklistItem[] | PageResult<ChecklistItem>>(['checklist', templateId, 'items'], `/checklists/${encodeURIComponent(templateId)}/items`)
  const [name, setName] = useState('')
  const [requirement, setRequirement] = useState('required')
  const [severity, setSeverity] = useState('warning')
  const [condition, setCondition] = useState('')
  const [explanation, setExplanation] = useState('')
  const [message, setMessage] = useState('')
  const addItem = useMutation({
    mutationFn: () => api.post(`/checklists/${encodeURIComponent(templateId)}/items`, {
      name, requirement, severity, condition: requirement === 'conditional' ? condition : undefined, explanation,
    }),
    onSuccess: async () => {
      setName(''); setCondition(''); setExplanation(''); setMessage('')
      await queryClient.invalidateQueries({ queryKey: ['checklist', templateId, 'items'] })
    },
    onError: (error) => setMessage(queryErrorMessage(error)),
  })
  return <div className="page">
    <PageHeading title={templateQuery.data?.name ?? 'Checklist items'} description={`Configure requirements for ${templateQuery.data?.process?.replaceAll('_', ' ') ?? 'this process'}; conditional items require a valid condition.`} actions={<Link className="button button-quiet" to="/checklists"><ArrowLeft size={15} /> Checklists &amp; Rules</Link>} />
    {message && <div className="form-alert">{message}</div>}
    <section className="panel"><div className="section-title"><div><h2>Checklist items</h2><p>Items are evaluated against the current RFQ evidence by the service.</p></div></div>
      <DataState isLoading={itemsQuery.isLoading} error={itemsQuery.error} retry={() => void itemsQuery.refetch()}>
        {asPage(itemsQuery.data).items.length ? <div className="table-scroll"><table><thead><tr><th>Requirement</th><th>Type</th><th>Condition</th><th>Severity</th><th>Explanation</th><th>State</th></tr></thead><tbody>{asPage(itemsQuery.data).items.map((item) => <tr key={item.id}><td><strong>{item.name ?? 'Checklist item'}</strong></td><td>{item.requirement ?? item.type ?? 'required'}</td><td>{item.condition ?? '—'}</td><td><StatusBadge value={item.severity} /></td><td>{item.explanation ?? '—'}</td><td><StatusBadge value={item.enabled === false ? 'disabled' : 'enabled'} /></td></tr>)}</tbody></table></div> : <EmptyState title="No checklist items" detail="Add a required, conditional or optional requirement to this process checklist." />}
      </DataState>
    </section>
    <section className="panel"><div className="section-title"><div><h2>Add requirement</h2><p>Do not use arbitrary code in condition expressions; validation is performed by the backend.</p></div></div>
      <form className="form-grid" onSubmit={(event) => { event.preventDefault(); addItem.mutate() }}>
        <label>Requirement name<input required value={name} onChange={(event) => setName(event.target.value)} /></label>
        <label>Requirement type<select value={requirement} onChange={(event) => setRequirement(event.target.value)}><option value="required">Required</option><option value="conditional">Conditional</option><option value="optional">Optional</option></select></label>
        {requirement === 'conditional' && <label>Condition <span className="required">*</span><input required value={condition} onChange={(event) => setCondition(event.target.value)} placeholder="Validated condition expression" /></label>}
        <label>Severity<select value={severity} onChange={(event) => setSeverity(event.target.value)}><option value="info">Info</option><option value="warning">Warning</option><option value="critical">Critical</option></select></label>
        <label className="span-2">Explanation<textarea rows={2} value={explanation} onChange={(event) => setExplanation(event.target.value)} /></label>
        <div className="form-actions span-2"><Button type="submit" disabled={addItem.isPending || !name.trim() || (requirement === 'conditional' && !condition.trim())}>{addItem.isPending ? 'Saving…' : 'Add checklist item'}</Button></div>
      </form>
    </section>
  </div>
}

type ExportJob = { id: string; format?: string; status?: string; created_at?: string; filename?: string; download_url?: string; include_unresolved?: boolean }

export function ReportsPage() {
  const queryClient = useQueryClient()
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') ?? 'exports'
  const selectedRfq = params.get('rfq_id') ?? ''
  const rfqsQuery = useResource<Rfq[] | PageResult<Rfq>>(['rfqs', 'export-select'], '/rfqs?page=1&page_size=100')
  const exportsQuery = useResource<ExportJob[] | PageResult<ExportJob>>(['exports'], '/exports')
  const jobsQuery = useResource<Array<{ id: string; status?: string; job_type?: string; created_at?: string; error?: string }> | PageResult<{ id: string; status?: string; job_type?: string; created_at?: string; error?: string }>>(['processing-jobs'], '/processing/jobs?page=1&page_size=50')
  const [format, setFormat] = useState('xlsx')
  const [includeUnresolved, setIncludeUnresolved] = useState(true)
  const [errorText, setErrorText] = useState('')
  const [downloadError, setDownloadError] = useState('')
  const createExport = useMutation({
    mutationFn: () => api.post('/exports', { format, include_unresolved: includeUnresolved, rfq_ids: selectedRfq ? [selectedRfq] : [] }),
    onSuccess: async () => { setErrorText(''); await queryClient.invalidateQueries({ queryKey: ['exports'] }) },
    onError: (error) => setErrorText(queryErrorMessage(error)),
  })
  const exportRows = asPage(exportsQuery.data).items
  return <div className="page">
    <PageHeading title="Reports & Exports" description="Generate handoff files from persisted, reviewed backend state." actions={<Link className="button button-secondary" to="/reports/audit"><Activity size={15} /> Audit trail</Link>} />
    <div className="tabs"><button className={tab === 'exports' ? 'tab tab-active' : 'tab'} onClick={() => setParams({ tab: 'exports' })}>Exports</button><button className={tab === 'processing' ? 'tab tab-active' : 'tab'} onClick={() => setParams({ tab: 'processing' })}>Processing jobs</button><button className={tab === 'notifications' ? 'tab tab-active' : 'tab'} onClick={() => setParams({ tab: 'notifications' })}>Notifications</button></div>
    {tab === 'exports' && <section className="panel">
      <div className="section-title"><div><h2>Create handoff export</h2><p>Unresolved items remain labelled in the exported record.</p></div></div>
      <div className="export-controls"><label>RFQ scope<select value={selectedRfq} onChange={(event) => { const next = new URLSearchParams(params); if (event.target.value) next.set('rfq_id', event.target.value); else next.delete('rfq_id'); setParams(next) }}><option value="">All accessible RFQs</option>{asPage(rfqsQuery.data).items.map((rfq) => <option key={rfq.id} value={rfq.id}>{rfqReference(rfq)} · {customerName(rfq)}</option>)}</select></label><label>Format<select value={format} onChange={(event) => setFormat(event.target.value)}><option value="xlsx">Excel (.xlsx)</option><option value="pdf">PDF</option></select></label><label className="checkbox-label"><input type="checkbox" checked={includeUnresolved} onChange={(event) => setIncludeUnresolved(event.target.checked)} /> Include unresolved items and warnings</label><Button disabled={createExport.isPending} onClick={() => createExport.mutate()}>{createExport.isPending ? 'Queueing…' : 'Create export'}</Button></div>
      {errorText && <div className="form-alert">{errorText}</div>}
      {downloadError && <div className="form-alert">{downloadError}</div>}
      {createExport.isSuccess && <div className="positive-note"><Check size={15} /> Export request submitted. Refresh the list to check job status.</div>}
      <DataState isLoading={exportsQuery.isLoading} error={exportsQuery.error} retry={() => void exportsQuery.refetch()}>
        {exportRows.length ? <div className="table-scroll"><table><thead><tr><th>Export</th><th>Format</th><th>Status</th><th>Requested</th><th>Unresolved warning</th><th>Download</th></tr></thead><tbody>{exportRows.map((job) => <tr key={job.id}><td>{job.filename ?? `Export ${job.id}`}</td><td>{job.format?.toUpperCase() ?? '—'}</td><td><StatusBadge value={job.status} /></td><td>{formatDate(job.created_at)}</td><td>{job.include_unresolved ? 'Included and labelled' : '—'}</td><td>{job.download_url || job.status === 'completed' ? <button className="text-button" onClick={() => void downloadFile(job.download_url || `/api/v1/exports/${encodeURIComponent(job.id)}/download`, job.filename ?? `rfq-export.${job.format === 'pdf' ? 'pdf' : 'xlsx'}`).catch((error) => setDownloadError(queryErrorMessage(error)))}><Download size={14} /> Download</button> : <span className="muted">Available when complete</span>}</td></tr>)}</tbody></table></div> : <EmptyState title="No exports yet" detail="Create an Excel or PDF handoff after reviewing an RFQ." />}
      </DataState>
    </section>}
    {tab === 'processing' && <section className="panel"><div className="section-title"><div><h2>Processing queue</h2><p>Processing status is separate from RFQ review lifecycle.</p></div><Button variant="secondary" onClick={() => void jobsQuery.refetch()}><RefreshCw size={14} /> Refresh</Button></div>
      <DataState isLoading={jobsQuery.isLoading} error={jobsQuery.error} retry={() => void jobsQuery.refetch()}>
        {asPage(jobsQuery.data).items.length ? <div className="table-scroll"><table><thead><tr><th>Job</th><th>Type</th><th>Status</th><th>Created</th><th>Details</th></tr></thead><tbody>{asPage(jobsQuery.data).items.map((job) => <tr key={job.id}><td>{job.id}</td><td>{job.job_type ?? 'Processing'}</td><td><StatusBadge value={job.status} /></td><td>{formatDate(job.created_at)}</td><td>{job.error ?? '—'}</td></tr>)}</tbody></table></div> : <EmptyState title="No processing jobs" detail="Queued and completed file processing jobs will appear here." />}
      </DataState>
    </section>}
    {tab === 'notifications' && <NotificationsPanel />}
  </div>
}

function NotificationsPanel() {
  const query = useResource<Array<{ id: string; title?: string; message?: string; created_at?: string; read?: boolean }>>(['notifications'], '/notifications')
  return <section className="panel"><div className="section-title"><div><h2>Notifications</h2><p>Processing and assignment notices for your account.</p></div></div><DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
    {query.data?.length ? <div className="activity-list">{query.data.map((item) => <div key={item.id} className="activity-row"><span className="activity-mark"><Bell size={13} /></span><div><strong>{item.title ?? 'Notification'}</strong><p>{item.message ?? ''}</p></div><time>{formatDate(item.created_at)}</time></div>)}</div> : <EmptyState title="No notifications" detail="New job and assignment notifications will appear here." />}
  </DataState></section>
}

export function AuditPage() {
  const query = useResource<Array<{ id: string; actor?: string; action?: string; target?: string; reason?: string; created_at?: string; before?: unknown; after?: unknown }> | PageResult<{ id: string; actor?: string; action?: string; target?: string; reason?: string; created_at?: string; before?: unknown; after?: unknown }>>(['audit-events'], '/audit/events?page=1&page_size=100')
  const events = asPage(query.data).items
  return <div className="page"><PageHeading title="Audit trail" description="Append-only record of user actions. This view is read-only." actions={<Link className="button button-quiet" to="/reports"><ArrowLeft size={15} /> Reports</Link>} />
    <section className="panel"><DataState isLoading={query.isLoading} error={query.error} retry={() => void query.refetch()}>
      {events.length ? <div className="table-scroll"><table><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Target</th><th>Reason</th><th>Change summary</th></tr></thead><tbody>{events.map((event) => <tr key={event.id}><td>{formatDate(event.created_at)}</td><td>{event.actor ?? '—'}</td><td>{event.action ?? '—'}</td><td>{event.target ?? '—'}</td><td>{event.reason ?? '—'}</td><td>{event.before || event.after ? <details><summary>View change</summary><pre>{JSON.stringify({ before: event.before, after: event.after }, null, 2)}</pre></details> : '—'}</td></tr>)}</tbody></table></div> : <EmptyState title="No audit events" detail="Persisted review decisions and configuration changes will be listed here." />}
    </DataState></section>
  </div>
}

type Organisation = { id?: string; name?: string; settings?: Record<string, unknown> }

export function SettingsPage() {
  const queryClient = useQueryClient()
  const orgQuery = useResource<Organisation>(['organisation'], '/organisations/current')
  const usersQuery = useResource<User[] | PageResult<User>>(['users'], '/users?page=1&page_size=100')
  const [name, setName] = useState('')
  const [newEmail, setNewEmail] = useState('')
  const [role, setRole] = useState('estimator')
  const [message, setMessage] = useState('')
  const [invitationUrl, setInvitationUrl] = useState('')
  const updateOrg = useMutation({
    mutationFn: () => api.patch('/organisations/current', { name }),
    onSuccess: async () => { setMessage('Organisation settings saved.'); await queryClient.invalidateQueries({ queryKey: ['organisation'] }) },
    onError: (error) => setMessage(queryErrorMessage(error)),
  })
  const addUser = useMutation({
    mutationFn: () => api.post<{ invitation_token: string }>('/users/invitations', { email: newEmail, role }),
    onSuccess: async (result) => {
      setMessage('Invitation created; no email was sent. Share this one-time link using your approved secure channel.')
      setInvitationUrl(`${window.location.origin}/accept-invitation?token=${encodeURIComponent(result.invitation_token)}`)
      setNewEmail('')
      await queryClient.invalidateQueries({ queryKey: ['users'] })
    },
    onError: (error) => setMessage(queryErrorMessage(error)),
  })
  const changeRole = useMutation({
    mutationFn: ({ userId, nextRole }: { userId: string; nextRole: string }) => api.patch(`/users/${encodeURIComponent(userId)}/role`, { role: nextRole }),
    onSuccess: async () => { setMessage('Role updated.'); await queryClient.invalidateQueries({ queryKey: ['users'] }) },
    onError: (error) => setMessage(queryErrorMessage(error)),
  })
  const organisation = orgQuery.data
  useEffect(() => {
    if (organisation?.name) setName(organisation.name)
  }, [organisation?.name])
  const users = asPage(usersQuery.data).items
  return <div className="page">
    <PageHeading title="Users & Settings" description="Manage organisation details and role-based user access." />
    {message && <div className={/saved|created|updated/.test(message) ? 'positive-note' : 'form-alert'}>{message}</div>}
    {invitationUrl && <div className="invitation-link"><label>One-time invitation link<input readOnly value={invitationUrl} onFocus={(event) => event.target.select()} /></label><Button variant="secondary" onClick={() => void navigator.clipboard.writeText(invitationUrl).then(() => setMessage('Invitation link copied. No email was sent.')).catch(() => setMessage('Clipboard access was denied; select and copy the invitation link.'))}><Clipboard size={14} /> Copy link</Button></div>}
    <section className="panel settings-panel"><div className="section-title"><div><h2>Organisation</h2><p>Tenant membership is determined by the authenticated session.</p></div></div>
      <DataState isLoading={orgQuery.isLoading} error={orgQuery.error} retry={() => void orgQuery.refetch()}>
        {organisation && <form className="inline-edit-form" onSubmit={(event) => { event.preventDefault(); updateOrg.mutate() }}><label>Organisation name<input value={name} onChange={(event) => setName(event.target.value)} /></label><Button type="submit" disabled={updateOrg.isPending || !name.trim()}>{updateOrg.isPending ? 'Saving…' : 'Save settings'}</Button></form>}
      </DataState>
    </section>
    <section className="panel settings-panel"><div className="section-title"><div><h2>Users and roles</h2><p>Role changes and invitations are enforced by the backend.</p></div></div>
      <form className="invite-form" onSubmit={(event) => { event.preventDefault(); addUser.mutate() }}><label>Email<input type="email" required value={newEmail} onChange={(event) => setNewEmail(event.target.value)} /></label><label>Role<select value={role} onChange={(event) => setRole(event.target.value)}><option value="estimator">Estimator</option><option value="sales_coordinator">Sales coordinator</option><option value="manager">Manager</option><option value="viewer">Viewer</option><option value="org_admin">Organisation admin</option></select></label><Button type="submit" disabled={addUser.isPending || !newEmail}>{addUser.isPending ? 'Inviting…' : 'Create invitation'}</Button></form>
      <DataState isLoading={usersQuery.isLoading} error={usersQuery.error} retry={() => void usersQuery.refetch()}>
        {users.length ? <div className="table-scroll"><table><thead><tr><th>User</th><th>Email</th><th>Role</th><th>Access</th></tr></thead><tbody>{users.map((user) => <tr key={user.id}><td>{user.full_name ?? user.name ?? '—'}</td><td>{user.email}</td><td><select aria-label={`Role for ${user.email}`} value={user.role ?? 'viewer'} onChange={(event) => changeRole.mutate({ userId: user.id, nextRole: event.target.value })}><option value="estimator">Estimator</option><option value="sales_coordinator">Sales coordinator</option><option value="manager">Manager</option><option value="viewer">Viewer</option><option value="org_admin">Organisation admin</option></select></td><td><StatusBadge value="active" /></td></tr>)}</tbody></table></div> : <EmptyState title="No user records" detail="Users returned by the organisation membership API will appear here." />}
      </DataState>
    </section>
    <div className="note-banner">This application does not store authentication credentials in its frontend forms. Session and role enforcement are server-side.</div>
  </div>
}
