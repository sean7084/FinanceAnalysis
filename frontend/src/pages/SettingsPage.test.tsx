import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it } from 'vitest'
import { MemoryRouter } from 'react-router-dom'

import { I18nProvider } from '../i18n'
import { SettingsPage } from './SettingsPage'

function renderPage() {
  return render(
    <I18nProvider>
      <MemoryRouter>
        <SettingsPage />
      </MemoryRouter>
    </I18nProvider>,
  )
}

beforeEach(() => {
  localStorage.setItem('finance_locale', 'en-US')
})

describe('SettingsPage', () => {
  it('renders the display language selector with both options', () => {
    renderPage()

    const select = screen.getByLabelText('Display Language') as HTMLSelectElement
    expect(select).toBeInTheDocument()
    expect(screen.getByRole('option', { name: '简体中文' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'English' })).toBeInTheDocument()
    expect(select.value).toBe('en-US')
  })

  it('persists a language switch and re-renders in the chosen locale', async () => {
    const user = userEvent.setup()
    renderPage()

    await user.selectOptions(screen.getByLabelText('Display Language'), 'zh-CN')

    expect(localStorage.getItem('finance_locale')).toBe('zh-CN')
    expect(screen.getByText('设置')).toBeInTheDocument()
  })
})
