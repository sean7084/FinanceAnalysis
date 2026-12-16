import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'

import { useI18n } from '../../useI18n'

export interface MacroChartSeries {
  key: string
  label: string
}

interface MacroSeriesChartProps {
  title: string
  data: Array<Record<string, string | number | null>>
  series: MacroChartSeries[]
  loading: boolean
  error: string | null
  unavailableMessage?: string | null
}

const SERIES_COLORS = ['#35c96b', '#f3b54a', '#59a8ff', '#8f9bff', '#6fd3c1', '#f28b6d', '#d8b962']

/**
 * Multi-series line chart for a macro series, all monthly.
 *
 * `connectNulls` is false on purpose: a missing month is a gap, not a straight
 * line between its neighbours (the 2010 FXCM series is NULL by adjudication).
 */
export function MacroSeriesChart({
  title,
  data,
  series,
  loading,
  error,
  unavailableMessage,
}: MacroSeriesChartProps) {
  const { t } = useI18n()

  if (loading) {
    return (
      <div className="card chart-card">
        <h3>{title}</h3>
        <p>{t('common.loading')}</p>
      </div>
    )
  }
  if (error) {
    return (
      <div className="card chart-card">
        <h3>{title}</h3>
        <p className="status disconnected">{error}</p>
      </div>
    )
  }
  if (data.length === 0) {
    return (
      <div className="card chart-card">
        <h3>{title}</h3>
        <p className="status">{unavailableMessage ?? t('macro.unavailable')}</p>
      </div>
    )
  }
  return (
    <div className="card chart-card">
      <h3>{title}</h3>
      <ResponsiveContainer width="100%" height={280}>
        <LineChart data={data} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e2d42" />
          <XAxis dataKey="date" tick={{ fontSize: 11 }} minTickGap={40} />
          <YAxis tick={{ fontSize: 11 }} domain={['auto', 'auto']} />
          <Tooltip />
          <Legend />
          {series.map((item, index) => (
            <Line
              key={item.key}
              type="monotone"
              dataKey={item.key}
              name={item.label}
              stroke={SERIES_COLORS[index % SERIES_COLORS.length]}
              dot={false}
              connectNulls={false}
              isAnimationActive={false}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}
