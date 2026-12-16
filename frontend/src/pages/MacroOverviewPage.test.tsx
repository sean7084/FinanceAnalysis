import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { MacroOverviewPage } from './MacroOverviewPage'

const apiMocks = vi.hoisted(() => ({
  fetchMacroSnapshots: vi.fn(),
  fetchMacroCurrentContext: vi.fn(),
}))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return {
    ...actual,
    fetchMacroSnapshots: apiMocks.fetchMacroSnapshots,
    fetchMacroCurrentContext: apiMocks.fetchMacroCurrentContext,
  }
})

const rows = [
  { id: 1, date: '2026-09-01', pmi_manufacturing: '51.2', pmi_non_manufacturing: '53.1', cpi_yoy: '1.5', ppi_yoy: '-1.0', cn10y_yield: '2.5000', cny_usd: '7.100', fxcm_usdollar: '120.50', metadata: {} },
]

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  apiMocks.fetchMacroSnapshots.mockReset()
  apiMocks.fetchMacroCurrentContext.mockReset()
  apiMocks.fetchMacroSnapshots.mockResolvedValue(rows)
  apiMocks.fetchMacroCurrentContext.mockResolvedValue({ id: 1, macro_phase: 'RECOVERY', event_tag: '', starts_at: '2026-09-01', is_active: true })
})

describe('MacroOverviewPage', () => {
  it('renders the latest value of each series and the current phase', async () => {
    render(
      <I18nProvider>
        <MemoryRouter>
          <MacroOverviewPage />
        </MemoryRouter>
      </I18nProvider>,
    )

    expect(await screen.findByText('RECOVERY')).toBeInTheDocument()
    expect(await screen.findByText('51.2')).toBeInTheDocument()
    expect(screen.getByText('1.5')).toBeInTheDocument()
    expect(screen.getByText('2.500')).toBeInTheDocument()
  })
})
