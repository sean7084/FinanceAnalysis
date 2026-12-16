import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'

import { I18nProvider } from '../i18n'
import { resetQueryCache } from '../lib/queryCache'
import { EtfUniversePage } from './EtfUniversePage'

const apiMocks = vi.hoisted(() => ({ fetchEtfUniverse: vi.fn() }))

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual('../lib/api')
  return { ...actual, fetchEtfUniverse: apiMocks.fetchEtfUniverse }
})

const universeRow = {
  id: 12,
  ts_code: '512890.SH',
  name: 'Bank ETF',
  category: 'FINANCIAL',
  sub_category: 'BANK',
  benchmark: 'H30269.CSI',
  list_date: '2017-08-03',
  effective_list_date: '2017-09-01',
  is_rankable: true,
}

function renderPage() {
  return render(
    <I18nProvider>
      <MemoryRouter>
        <EtfUniversePage />
      </MemoryRouter>
    </I18nProvider>,
  )
}

describe('EtfUniversePage', () => {
  beforeEach(() => {
    localStorage.setItem('finance_locale', 'en-US')
    resetQueryCache()
    apiMocks.fetchEtfUniverse.mockReset()
    apiMocks.fetchEtfUniverse.mockResolvedValue({ count: 1, next: null, previous: null, results: [universeRow] })
  })

  it('asks the server for rankable rows only on open', async () => {
    renderPage()

    await waitFor(() => {
      expect(apiMocks.fetchEtfUniverse).toHaveBeenCalledWith({
        page: 1,
        pageSize: 20,
        search: '',
        isRankable: true,
      })
    })

    const table = await screen.findByRole('table')
    expect(within(table).getByText('H30269.CSI')).toBeInTheDocument()
    expect(within(table).getByText('Yes')).toBeInTheDocument()
  })

  it('re-queries with the search text and flips the rankable filter', async () => {
    const user = userEvent.setup()
    renderPage()

    await screen.findByText('H30269.CSI')

    await user.type(screen.getByPlaceholderText('Search by name or code'), 'bank')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    await waitFor(() => {
      expect(apiMocks.fetchEtfUniverse).toHaveBeenLastCalledWith({
        page: 1,
        pageSize: 20,
        search: 'bank',
        isRankable: true,
      })
    })

    await user.click(screen.getByRole('button', { name: 'Show All' }))
    await waitFor(() => {
      expect(apiMocks.fetchEtfUniverse).toHaveBeenLastCalledWith({
        page: 1,
        pageSize: 20,
        search: 'bank',
        isRankable: false,
      })
    })
  })
})
