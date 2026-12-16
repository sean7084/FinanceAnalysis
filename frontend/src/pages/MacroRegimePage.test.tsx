import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { MacroRegimePage } from './MacroRegimePage'

const apiMocks = vi.hoisted(() => ({ fetchMacroContexts: vi.fn() }))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return { ...actual, fetchMacroContexts: apiMocks.fetchMacroContexts }
})

const contexts = [
  {
    id: 1, context_key: 'current', macro_phase: 'RECOVERY', event_tag: 'rate_cut_cycle',
    is_active: true, starts_at: '2026-09-01', ends_at: null, notes: '', metadata: {},
  },
]

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  apiMocks.fetchMacroContexts.mockReset()
  apiMocks.fetchMacroContexts.mockResolvedValue(contexts)
})

describe('MacroRegimePage', () => {
  it('renders the phase history table', async () => {
    render(
      <I18nProvider>
        <MacroRegimePage />
      </I18nProvider>,
    )

    expect(await screen.findByText('RECOVERY')).toBeInTheDocument()
    expect(screen.getByText('rate_cut_cycle')).toBeInTheDocument()
    expect(apiMocks.fetchMacroContexts).toHaveBeenCalledWith(30)
  })
})
