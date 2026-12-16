import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { MacroGrowthPage } from './MacroGrowthPage'

const apiMocks = vi.hoisted(() => ({ fetchMacroSnapshots: vi.fn() }))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return { ...actual, fetchMacroSnapshots: apiMocks.fetchMacroSnapshots }
})

const rows = [
  { id: 1, date: '2026-06-01', pmi_manufacturing: '50.0', pmi_non_manufacturing: '51.0', metadata: {} },
  { id: 2, date: '2026-07-01', pmi_manufacturing: '50.4', pmi_non_manufacturing: '51.5', metadata: {} },
  { id: 3, date: '2026-08-01', pmi_manufacturing: '50.9', pmi_non_manufacturing: '52.0', metadata: {} },
  { id: 4, date: '2026-09-01', pmi_manufacturing: '51.2', pmi_non_manufacturing: '53.1', metadata: {} },
]

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
  resetQueryCache()
  apiMocks.fetchMacroSnapshots.mockReset()
  apiMocks.fetchMacroSnapshots.mockResolvedValue(rows)
})

describe('MacroGrowthPage', () => {
  it('renders the PMI chart title and the 3-month delta', async () => {
    render(
      <I18nProvider>
        <MacroGrowthPage />
      </I18nProvider>,
    )

    expect(await screen.findByText('3-month change')).toBeInTheDocument()
    expect(screen.getByText('1.20')).toBeInTheDocument()
    expect(screen.getByText('PMI')).toBeInTheDocument()
  })
})
