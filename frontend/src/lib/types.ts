export type User = {
  id: string
  email: string
  name?: string
  full_name?: string
  role?: string
  organisation?: { id: string; name: string }
  organisation_name?: string
}

export type Customer = {
  id: string
  name: string
  code?: string
  email?: string
  phone?: string
  updated_at?: string
}

export type Rfq = {
  id: string
  reference?: string
  rfq_reference?: string
  customer_reference?: string
  customer_rfq_reference?: string
  customer?: Customer | string
  customer_name?: string
  process?: string
  priority?: string
  owner?: string | { name?: string; full_name?: string }
  owner_name?: string
  received_at?: string
  received_date?: string
  due_at?: string
  due_date?: string
  status?: string
  lifecycle_status?: string
  processing_status?: string
  parts_count?: number
  updated_at?: string
}

export type Evidence = {
  document_name?: string
  document_id?: string
  page?: number
  sheet?: string
  cell?: string
  region?: string
  excerpt?: string
}

export type Finding = {
  id: string
  field_name?: string
  name?: string
  category?: string
  severity?: string
  status?: string
  value?: string | number | null
  chosen_value?: string
  reason?: string
  explanation?: string
  confidence?: number
  evidence?: Evidence | Evidence[]
  evidences?: Evidence[]
  candidates?: Array<{ value?: string | number | null; confidence?: number; evidence?: Evidence }>
  part_number?: string
}
