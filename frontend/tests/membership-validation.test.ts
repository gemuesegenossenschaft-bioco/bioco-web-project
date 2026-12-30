import { describe, expect, it } from 'vitest'
import { INTRANET_FIELD_NAMES, buildIntranetSignupPayload, validateMembership } from '@/lib/membership'

// D.1 — faithful extraction of the current /api/forms/membership validation.
// No behavior change: same required fields, notify-only backend unchanged.
const valid = {
  firstName: 'Anna',
  lastName: 'Muster',
  email: 'anna@example.ch',
  address: 'Dorfstrasse 1',
  zip: '5236',
  city: 'Gebenstorf',
  commitmentAccepted: [true, true, true, true],
  privacyAccept: true,
}

describe('validateMembership (D.1)', () => {
  it('accepts a complete, valid submission', () => {
    const r = validateMembership(valid)
    expect(r.ok).toBe(true)
    expect(r.errors).toEqual({})
  })

  it.each(['firstName', 'lastName', 'email', 'address', 'zip', 'city'] as const)(
    'rejects missing %s',
    (field) => {
      const r = validateMembership({ ...valid, [field]: '' })
      expect(r.ok).toBe(false)
      expect(r.errors[field]).toBeTruthy()
    }
  )

  it('requires privacy acceptance', () => {
    const r = validateMembership({ ...valid, privacyAccept: false })
    expect(r.ok).toBe(false)
    expect(r.errors.privacyAccept).toBeTruthy()
  })

  it('requires the commitment acknowledgement (Statuten-/Betriebsreglement)', () => {
    const missing = validateMembership({ ...valid, commitmentAccepted: undefined })
    expect(missing.ok).toBe(false)
    expect(missing.errors.commitment).toBeTruthy()

    const incomplete = validateMembership({ ...valid, commitmentAccepted: [true, true, false, true] })
    expect(incomplete.ok).toBe(false)
    expect(incomplete.errors.commitment).toBeTruthy()

    const empty = validateMembership({ ...valid, commitmentAccepted: [] })
    expect(empty.ok).toBe(false)
    expect(empty.errors.commitment).toBeTruthy()
  })

  it.each([
    ['four "false" strings', ['false', 'false', 'false', 'false']],
    ['true mixed with "true"', [true, 'true', true, true]],
    ['a missing item', [true, true, undefined, true]],
    ['too few items', [true, true, true]],
    ['too many items', [true, true, true, true, true]],
  ])('accepts only literal true acknowledgements: rejects %s', (_label, commitmentAccepted) => {
    const input = { ...valid, commitmentAccepted: commitmentAccepted as boolean[] }
    const r = validateMembership(input)
    expect(r.ok).toBe(false)
    expect(r.errors.commitment).toBeTruthy()
    expect(buildIntranetSignupPayload(input)[INTRANET_FIELD_NAMES.terms]).toBe('')
  })

  it('rejects a malformed email', () => {
    const r = validateMembership({ ...valid, email: 'not-an-email' })
    expect(r.ok).toBe(false)
    expect(r.errors.email).toBeTruthy()
  })
})
