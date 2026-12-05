import { describe, expect, it } from 'vitest'
import { rfqSchema } from './pages'

const validRfq = {
  customer_id: 'customer-1',
  customer_rfq_reference: 'CUST-1042',
  received_date: '2026-12-01',
  due_date: '',
  process: 'sheet_metal',
  priority: 'normal' as const,
  owner_id: '',
  notes: '',
}

describe('RFQ create validation', () => {
  it('accepts a draft with optional due date and owner left blank', () => {
    const result = rfqSchema.safeParse(validRfq)

    expect(result.success).toBe(true)
    if (result.success) {
      expect(result.data.due_date).toBeNull()
      expect(result.data.owner_id).toBeNull()
    }
  })

  it('accepts a complete draft with a due date after receipt', () => {
    expect(rfqSchema.safeParse({ ...validRfq, due_date: '2026-12-15' }).success).toBe(true)
  })

  it('rejects a missing customer reference', () => {
    expect(rfqSchema.safeParse({ ...validRfq, customer_rfq_reference: '' }).success).toBe(false)
  })

  it('rejects a due date earlier than the received date', () => {
    const result = rfqSchema.safeParse({ ...validRfq, due_date: '2026-11-30' })

    expect(result.success).toBe(false)
    if (!result.success) expect(result.error.issues[0]?.path).toEqual(['due_date'])
  })
})
