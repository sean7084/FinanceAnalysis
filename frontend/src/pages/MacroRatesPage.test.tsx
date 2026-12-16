import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { MacroRatesPage } from './MacroRatesPage'

const apiMocks = vi.hoisted(() => ({ fetchMacroSnapshots: vi.fn() }))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return { ...actual, fetchMacroSnapshots: apiMocks.fetchMacroSnapshots }
})

const rows = [
  {
    id: 1, date: '2026-09-01',
    cn6m_yield: '1.5', cn1y_yield: '1.6', cn3y_yield: '2.0', cn5y_yield: '2.2',
    cn7y_yield: '2.4', cn10y_yield: '2.5', cn30y_yield: '2.9', metadata: {},
  },
]

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  apiMocks.fetchMacroSnapshots.mockReset()
  apiMocks.fetchMacroSnapshots.mockResolvedValue(rows)
})

describe('MacroRatesPage', () => {
  it('renders the 10y-3y slope and the curve title', async () => {
    render(
      <I18nProvider>
        <MacroRatesPage />
      </I18nProvider>,
    )

    expect(await screen.findByText('0.500')).toBeInTheDocument()
    expect(screen.getByText('China government treasury curve')).toBeInTheDocument()
  })
})
