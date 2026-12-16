import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { MacroFxPage } from './MacroFxPage'

const apiMocks = vi.hoisted(() => ({ fetchMacroSnapshots: vi.fn() }))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return { ...actual, fetchMacroSnapshots: apiMocks.fetchMacroSnapshots }
})

const rows = [
  { id: 1, date: '2010-06-01', fxcm_usdollar: null, cny_usd: '6.800', metadata: {} },
  { id: 2, date: '2026-09-01', fxcm_usdollar: '120.50', cny_usd: '7.100', metadata: {} },
]

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  apiMocks.fetchMacroSnapshots.mockReset()
  apiMocks.fetchMacroSnapshots.mockResolvedValue(rows)
})

describe('MacroFxPage', () => {
  it('renders the latest dollar index and CNY, and states the 2010 gap', async () => {
    render(
      <I18nProvider>
        <MacroFxPage />
      </I18nProvider>,
    )

    expect(await screen.findByText('120.50')).toBeInTheDocument()
    expect(screen.getByText('7.100')).toBeInTheDocument()
    expect(screen.getByText(/missing for all of 2010/)).toBeInTheDocument()
  })
})
