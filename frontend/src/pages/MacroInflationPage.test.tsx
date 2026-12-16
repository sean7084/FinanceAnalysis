import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { MacroInflationPage } from './MacroInflationPage'

const apiMocks = vi.hoisted(() => ({ fetchMacroSnapshots: vi.fn() }))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return { ...actual, fetchMacroSnapshots: apiMocks.fetchMacroSnapshots }
})

const rows = [
  { id: 1, date: '2026-08-01', cpi_yoy: '1.2', ppi_yoy: '-1.4', metadata: {} },
  { id: 2, date: '2026-09-01', cpi_yoy: '1.5', ppi_yoy: '-1.0', metadata: {} },
]

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  apiMocks.fetchMacroSnapshots.mockReset()
  apiMocks.fetchMacroSnapshots.mockResolvedValue(rows)
})

describe('MacroInflationPage', () => {
  it('renders the CPI-PPI scissors and the chart title', async () => {
    render(
      <I18nProvider>
        <MacroInflationPage />
      </I18nProvider>,
    )

    expect(await screen.findByText('2.50')).toBeInTheDocument()
    expect(screen.getByText('CPI / PPI / Scissors')).toBeInTheDocument()
  })
})
