import type { DashboardCandidateFilters } from './dashboardCandidateFilters'

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? '/api/v1'

export class ApiRequestError extends Error {
  status: number
  detail?: string

  constructor(message: string, status: number, detail?: string) {
    super(message)
    this.name = 'ApiRequestError'
    this.status = status
    this.detail = detail
  }
}

export interface Paginated<T> {
  count: number
  next: string | null
  previous: string | null
  results: T[]
}

export interface MacroContextDto {
  id: number
  macro_phase: string
  event_tag: string
  starts_at: string
  is_active: boolean
}

export interface SignalEventDto {
  id: number
  signal_type: string
  signal_type_display?: string
  asset_symbol?: string
  asset_name?: string
  timestamp?: string
  description?: string
}

export interface AlertEventDto {
  id: number
  status: string
  alert_name?: string
  asset_symbol?: string | null
  // The evaluated value that tripped the rule; DRF renders the Decimal as a string.
  // `null` for asset-less health rules, which page on a verdict rather than a number.
  trigger_value?: string | null
  message?: string
  metadata?: {
    condition_type?: string
    reason_code?: string
    // The freshness domain a `DATA_STALE` event names (e.g. `stock_factor_scores`).
    domain?: string
    [key: string]: unknown
  }
  // Channels that actually dispatched when the notification task ran; empty means the
  // event is recorded `FAILED`. `websocket` only appears when an ASGI server delivered it.
  dispatched_channels?: string[]
  notified_at?: string | null
  created_at?: string
}

export interface CandidateDto {
  id: number
  asset_symbol: string
  asset_name: string
  composite_score: number
  bottom_probability_score: number
  prediction_horizon?: number
  target_price?: number | null
  stop_loss_price?: number | null
  risk_reward_ratio?: number | null
  trade_score?: number | null
  suggested?: boolean
}

export interface DashboardStockRowDto {
  asset_id: number
  asset_symbol: string
  asset_name: string
  date: string
  candidate_rank?: number | null
  candidate_rank_value?: number | null
  composite_score: number
  bottom_probability_score: number
  fundamental_score: number
  capital_flow_score: number
  technical_score: number
  pe_ttm_percentile_score: number | null
  pb_percentile_score: number | null
  roe_trend_score: number | null
  main_force_flow_score: number | null
  margin_flow_score: number | null
  technical_reversal_score: number | null
  current_close: number | null
  rsi: number | null
  macd: number | null
  bb_upper: number | null
  bb_lower: number | null
  sma_60: number | null
  heuristic_label: string
  heuristic_up_probability: number | null
  heuristic_confidence: number | null
  heuristic_trade_score: number | null
  heuristic_target_price: number | null
  heuristic_stop_loss_price: number | null
  heuristic_risk_reward_ratio: number | null
  heuristic_suggested: boolean
  lightgbm_label: string
  lightgbm_up_probability: number | null
  lightgbm_confidence: number | null
  lightgbm_trade_score: number | null
  lightgbm_target_price: number | null
  lightgbm_stop_loss_price: number | null
  lightgbm_risk_reward_ratio: number | null
  lightgbm_suggested: boolean
  lstm_label: string
  lstm_up_probability: number | null
  lstm_confidence: number | null
  lstm_trade_score: number | null
  lstm_target_price: number | null
  lstm_stop_loss_price: number | null
  lstm_risk_reward_ratio: number | null
  lstm_suggested: boolean
}

export interface DashboardStocksQuery {
  predictionHorizon?: number
  pageSize?: number
  candidateFilters?: DashboardCandidateFilters
}

export interface AssetDto {
  id: number
  symbol: string
  name: string
}

export interface OhlcvDto {
  date: string
  open: string
  high: string
  low: string
  close: string
}

/**
 * Present only when the endpoint found no stored rows and queued a generation
 * pass instead of running the model on the request. `unavailable` means the queue
 * could not be reached, so the page should say the reading is absent rather than
 * implying something is coming.
 */
export interface PredictionGenerationDto {
  status: 'queued' | 'unavailable'
  scope: string
  already_queued?: boolean
  reason?: string
}

export interface PredictionStockDto {
  stock_code: string
  date: string
  generation?: PredictionGenerationDto
  results: Array<{
    horizon_days: number
    up: number
    flat: number
    down: number
    confidence: number
    predicted_label: string
    target_price?: number | string | null
    stop_loss_price?: number | string | null
    risk_reward_ratio?: number | string | null
    trade_score?: number | string | null
    suggested?: boolean
  }>
}

export interface LightGBMPredictionStockDto {
  stock_code: string
  date: string
  generation?: PredictionGenerationDto
  results: Array<{
    horizon_days: number
    up: number
    flat: number
    down: number
    confidence: number
    predicted_label: string
    model_version?: string
    target_price?: number | string | null
    stop_loss_price?: number | string | null
    risk_reward_ratio?: number | string | null
    trade_score?: number | string | null
    suggested?: boolean
  }>
}

export interface ModelVersionDto {
  id: number
  model_type: string
  version: string
  status: string
  artifact_path: string
  metrics: Record<string, number | string>
  feature_schema: string[]
  training_window_start: string | null
  training_window_end: string | null
  trained_at: string | null
  is_active: boolean
  metadata: Record<string, unknown>
}

export interface LightGBMModelArtifactDto {
  id: number
  horizon_days: number
  version: string
  status: string
  artifact_path: string
  metrics_json: Record<string, number | string>
  feature_names: string[]
  training_window_start: string | null
  training_window_end: string | null
  trained_at: string | null
  is_active: boolean
  feature_importance: Record<string, number>
  metadata: Record<string, unknown>
}

export interface LightGBMPredictionDto {
  id: number
  asset: number
  asset_symbol: string
  asset_name: string
  date: string
  candidate_rank?: number | null
  candidate_rank_value?: number | null
  horizon_days: number
  up_probability: number
  flat_probability: number
  down_probability: number
  lstm_label: string
  lstm_up_probability: number | null
  lstm_confidence: number | null
  lstm_trade_score: number | null
  lstm_target_price: number | null
  lstm_stop_loss_price: number | null
  lstm_risk_reward_ratio: number | null
  lstm_suggested: boolean
  predicted_label: string
  confidence: number
  model_artifact: number | null
  model_version: string
  model_horizon: number | null
  feature_snapshot: Record<string, number>
  raw_scores: Record<string, number>
  calibrated_scores: Record<string, number>
  metadata: Record<string, unknown>
}

export interface EnsembleWeightSnapshotDto {
  id: number
  date: string
  lightgbm_weight: number
  lstm_weight: number
  heuristic_weight: number
  basis_lookback_days: number
  basis_metrics: Record<string, number>
}

export interface FeatureImportanceTrendSnapshotDto {
  model_artifact: number
  model_version: string
  trained_at: string | null
  importance_score: number
  importance_rank: number
  created_at: string
}

export interface FeatureImportanceTrendDto {
  feature_name: string
  snapshots: FeatureImportanceTrendSnapshotDto[]
}

export interface FeatureImportanceTrendGroupDto {
  horizon_days: number
  feature_trends: FeatureImportanceTrendDto[]
}

export interface FeatureImportanceTrendResponseDto {
  limit_models: number
  top_n: number
  results: FeatureImportanceTrendGroupDto[]
}

export interface BacktestRunProgressDto {
  processed_trading_days?: number | null
  total_trading_days?: number | null
}

export interface BacktestRunReportDto {
  progress?: BacktestRunProgressDto
  [key: string]: unknown
}

export interface BacktestRunDto {
  id: number
  name: string
  strategy_type: string
  status: string
  pending_control_action: string
  task_state: string
  // Seconds since the row's reference write (see apps/core/task_health.py); `null`
  // when the row has no timestamp to measure from.
  task_age_seconds: number | null
  has_stale_task_owner: boolean
  start_date: string
  end_date: string
  initial_capital: number
  final_value: number | null
  total_return: number | null
  annualized_return: number | null
  max_drawdown: number | null
  sharpe_ratio: number | null
  win_rate: number | null
  total_trades: number
  winning_trades: number
  parameters: Record<string, unknown>
  report: BacktestRunReportDto
  error_message: string
  started_at: string | null
  completed_at: string | null
  created_at: string
}

export interface BacktestRunActionResponseDto {
  id: number
  message: string
}

export interface BacktestTradeDto {
  id: number
  asset_symbol: string
  asset_name: string
  trade_date: string
  side: string
  quantity: number | string
  price: number | string
  fee: number | string
  slippage: number | string
  amount: number | string
  pnl: number | string
  signal_payload: Record<string, unknown>
}

export interface BacktestComparisonPointDto {
  date: string
  value: number
  drawdown: number
}

export interface BacktestComparisonSeriesDto {
  key: string
  label: string
  kind: 'backtest' | 'benchmark'
  run_id?: number
  index_code?: string
  prediction_source?: string
  points: BacktestComparisonPointDto[]
  total_return: number | null
  max_drawdown: number | null
}

export interface BacktestComparisonTargetDto {
  id: number | string
  name: string
  status: string
}

export interface BacktestComparisonPayloadDto {
  run: {
    id: number
    name: string
    status: string
    start_date: string
    end_date: string
    initial_capital: number
    prediction_source: string
    compare_backtest_run_id?: number | null
  }
  series: BacktestComparisonSeriesDto[]
  compare_target: BacktestComparisonTargetDto | null
  available_series_keys: string[]
  message: string | null
}

export interface BacktestCreatePayload {
  name: string
  strategy_type: 'PREDICTION_THRESHOLD'
  start_date: string
  end_date: string
  initial_capital: string
  parameters: {
    prediction_source: 'heuristic' | 'lightgbm' | 'lstm'
    top_n: number
    horizon_days: 3 | 7 | 30
    up_threshold: number
    entry_weekdays?: Array<'MON' | 'TUE' | 'WED' | 'THU' | 'FRI'>
    holding_period_days: number
    capital_fraction_per_entry: number
    candidate_mode?: 'top_n' | 'trade_score'
    top_n_metric?: 'trade_score' | 'up_prob_3d' | 'up_prob_7d' | 'up_prob_30d'
      | 'up_minus_down_3d' | 'up_minus_down_7d' | 'up_minus_down_30d'
    trade_score_scope?: 'independent' | 'combined'
    trade_score_threshold?: number
    max_positions?: number
    use_macro_context?: boolean
    enable_stop_target_exit?: boolean
    compare_backtest_run_id?: number
  }
}

function isPaginated<T>(payload: unknown): payload is Paginated<T> {
  return (
    typeof payload === 'object' &&
    payload !== null &&
    'results' in payload &&
    Array.isArray((payload as Paginated<T>).results)
  )
}

const JSON_HEADERS: HeadersInit = { 'Content-Type': 'application/json' }

function extractErrorDetail(payload: unknown): string | undefined {
  if (!payload || typeof payload !== 'object') return undefined

  const record = payload as Record<string, unknown>
  const candidates = [record.detail, record.message, record.error, record.non_field_errors]

  for (const item of candidates) {
    if (typeof item === 'string' && item.trim()) {
      return item.trim()
    }
    if (Array.isArray(item) && item.length > 0) {
      const first = item[0]
      if (typeof first === 'string' && first.trim()) {
        return first.trim()
      }
    }
  }

  return undefined
}

async function toApiRequestError(response: Response, prefix: string): Promise<ApiRequestError> {
  let detail: string | undefined
  try {
    const payload = (await response.json()) as unknown
    detail = extractErrorDetail(payload)
  } catch {
    detail = undefined
  }

  return new ApiRequestError(`${prefix}: ${response.status}`, response.status, detail)
}

export async function apiGet<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    method: 'GET',
    headers: JSON_HEADERS,
  })

  if (!response.ok) {
    throw await toApiRequestError(response, `GET ${path} failed`)
  }

  return response.json() as Promise<T>
}

export async function apiPost<T>(path: string, body: object): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  })

  if (!response.ok) {
    throw await toApiRequestError(response, `POST ${path} failed`)
  }

  return response.json() as Promise<T>
}

export async function apiDelete<T>(path: string): Promise<T | null> {
  const response = await fetch(`${API_BASE}${path}`, {
    method: 'DELETE',
    headers: JSON_HEADERS,
  })

  if (!response.ok) {
    throw await toApiRequestError(response, `DELETE ${path} failed`)
  }

  if (response.status === 204) {
    return null
  }

  const text = await response.text()
  if (!text.trim()) {
    return null
  }

  return JSON.parse(text) as T
}

async function apiGetSafe<T>(path: string, fallback: T): Promise<T> {
  try {
    return await apiGet<T>(path)
  } catch {
    return fallback
  }
}

export interface DashboardSummaryDto {
  macro_phase: string
  prediction_signals: number
  alert_triggers: number
  completed_backtests: number
  avg_bottom_probability: number
  generated_at: string
}

const DASHBOARD_SUMMARY_FALLBACK: DashboardSummaryDto = {
  macro_phase: 'N/A',
  prediction_signals: 0,
  alert_triggers: 0,
  completed_backtests: 0,
  avg_bottom_probability: 0,
  generated_at: '',
}

/**
 * Single-call replacement for the seven requests `fetchDashboardDataLegacy`
 * fires. Served by `GET /dashboard/stocks/summary/`, which computes the same six
 * values server-side and caches them per user, because the alert count is
 * owner-scoped.
 *
 * Two values may legitimately differ from the legacy result: `alertTriggers` and
 * `completedBacktests` are true counts, where the legacy code tallied within a
 * capped page (200 and 50 rows) and so silently saturated. `completedBacktests`
 * is the visible one -- it reported at most 50 against a real total of 431.
 *
 * Uses `apiGet` directly rather than `apiGetSafe`, and degrades explicitly, because
 * swallowing the failure into placeholder zeros made a completely dead backend look
 * like a working dashboard with no data: the six KPI cards rendered `0` and `N/A`
 * with no error anywhere, and only the table below noticed. `degraded` separates
 * "the endpoint did not answer" from "these are the numbers".
 */
export async function fetchDashboardData() {
  let degraded = false
  let summary: DashboardSummaryDto
  try {
    summary = await apiGet<DashboardSummaryDto>('/dashboard/stocks/summary/')
  } catch {
    summary = DASHBOARD_SUMMARY_FALLBACK
    degraded = true
  }

  return {
    macroPhase: summary.macro_phase || 'N/A',
    predictionSignals: summary.prediction_signals ?? 0,
    alertTriggers: summary.alert_triggers ?? 0,
    completedBacktests: summary.completed_backtests ?? 0,
    avgBottomProbability: summary.avg_bottom_probability ?? 0,
    degraded,
  }
}

/** Retained for one release so the switch to the summary endpoint is reversible. */
export async function fetchDashboardDataLegacy() {
  const [macroCurrent, macroList, recentSignals, recentAlerts, backtests, screener] = await Promise.all([
    apiGetSafe<MacroContextDto | { detail: string }>('/macro/contexts/current/', { detail: 'No active context found.' }),
    apiGetSafe<Paginated<MacroContextDto>>('/macro/contexts/?page_size=1', { count: 0, next: null, previous: null, results: [] }),
    apiGetSafe<Paginated<SignalEventDto>>('/signals/recent/?days=1&page_size=200', { count: 0, next: null, previous: null, results: [] }),
    apiGetSafe<Paginated<AlertEventDto>>('/alert-events/?page_size=200', { count: 0, next: null, previous: null, results: [] }),
    apiGetSafe<Paginated<BacktestRunDto>>('/backtest/?page_size=50', { count: 0, next: null, previous: null, results: [] }),
    apiGetSafe<Paginated<CandidateDto> | { count: number; results: CandidateDto[] }>('/screener/bottom-candidates/?top_n=20', { count: 0, results: [] }),
  ])

  const macro = 'macro_phase' in macroCurrent ? macroCurrent : macroList.results[0]
  const activeAlerts = recentAlerts.results.filter((x) => x.status !== 'SENT').length
  const completedBacktests = backtests.results.filter((x) => x.status === 'COMPLETED').length

  const screenerRows = isPaginated<CandidateDto>(screener) ? screener.results : screener.results
  const avgBottomProbability = screenerRows.length
    ? screenerRows.reduce((acc, row) => acc + Number(row.bottom_probability_score), 0) / screenerRows.length
    : 0

  return {
    macroPhase: macro?.macro_phase ?? 'N/A',
    predictionSignals: recentSignals.count,
    alertTriggers: activeAlerts,
    completedBacktests,
    avgBottomProbability,
  }
}

export async function fetchDashboardProbabilityData() {
  // Prefer top screener symbol, then fallback to a stable large-cap symbol.
  let symbol = '600519'
  try {
    const screener = await fetchScreenerRows(1)
    if (screener.length > 0 && screener[0].asset_symbol) {
      symbol = screener[0].asset_symbol
    }
  } catch {
    // Keep fallback symbol when screener endpoint is unavailable.
  }

  const prediction = await fetchPredictionBySymbol(symbol)
  if (!prediction?.results?.length) {
    return { symbol, data: [] as Array<{ horizon: string; up: number; flat: number; down: number }> }
  }

  return {
    symbol,
    data: prediction.results.map((x) => ({
      horizon: `${x.horizon_days}D`,
      up: Number(x.up),
      flat: Number(x.flat),
      down: Number(x.down),
    })),
  }
}

export async function fetchScreenerRows(topN = 20, sortBy = 'bottom_probability_score', predictionHorizon = 7): Promise<CandidateDto[]> {
  const payload = await apiGet<Paginated<CandidateDto> | { count: number; results: CandidateDto[] }>(
    `/screener/bottom-candidates/?top_n=${topN}&sort_by=${encodeURIComponent(sortBy)}&prediction_horizon=${predictionHorizon}`,
  )
  if (isPaginated<CandidateDto>(payload)) {
    return payload.results
  }
  return payload.results
}

export async function fetchDashboardStocks(query: DashboardStocksQuery = {}): Promise<DashboardStockRowDto[]> {
  const params = new URLSearchParams()
  params.set('prediction_horizon', String(query.predictionHorizon ?? 7))
  params.set('page_size', String(query.pageSize ?? 120))

  if (query.candidateFilters) {
    params.set('prediction_source', query.candidateFilters.predictionSource)
    params.set('horizon_days', String(query.candidateFilters.horizonDays))
    params.set('candidate_mode', query.candidateFilters.candidateMode)
    params.set('up_threshold', String(query.candidateFilters.upThreshold))
    params.set('top_n', String(query.candidateFilters.topN))
    params.set('top_n_metric', query.candidateFilters.topNMetric)
    params.set('trade_score_scope', query.candidateFilters.tradeScoreScope)
    params.set('trade_score_threshold', String(query.candidateFilters.tradeScoreThreshold))
    params.set('max_positions', String(query.candidateFilters.maxPositions))
    params.set('use_macro_context', query.candidateFilters.useMacroContext ? 'true' : 'false')
  }

  const payload = await apiGet<Paginated<DashboardStockRowDto> | { count: number; results: DashboardStockRowDto[] }>(
    `/dashboard/stocks/?${params.toString()}`,
  )
  if (isPaginated<DashboardStockRowDto>(payload)) {
    return payload.results
  }
  return payload.results
}

export async function fetchMacroContexts(limit = 20): Promise<MacroContextDto[]> {
  const payload = await apiGet<Paginated<MacroContextDto>>(`/macro/contexts/?page_size=${limit}`)
  return payload.results
}

export interface MacroSnapshotDto {
  id: number
  date: string
  fxcm_usdollar: string | null
  cny_usd: string | null
  cn6m_yield: string | null
  cn1y_yield: string | null
  cn3y_yield: string | null
  cn5y_yield: string | null
  cn7y_yield: string | null
  cn10y_yield: string | null
  cn30y_yield: string | null
  pmi_manufacturing: string | null
  pmi_non_manufacturing: string | null
  cpi_yoy: string | null
  ppi_yoy: string | null
  metadata: Record<string, unknown>
  created_at: string
  updated_at: string
}

type MacroSnapshotPage = Paginated<MacroSnapshotDto>

// One request covers the whole table (~204 rows) under the 1000 page-size cap.
// The viewset orders newest-first, so the rows are reversed here.
export async function fetchMacroSnapshots(): Promise<MacroSnapshotDto[]> {
  const payload = await apiGet<MacroSnapshotPage>('/macro/snapshots/?page_size=1000')
  return [...payload.results].reverse()
}

export async function fetchMacroCurrentContext(): Promise<MacroContextDto | null> {
  const payload = await apiGetSafe<MacroContextDto | { detail: string }>(
    '/macro/contexts/current/',
    { detail: 'No active context found.' },
  )
  return 'macro_phase' in payload ? payload : null
}

export async function fetchBacktestRuns(limit = 20): Promise<BacktestRunDto[]> {
  const payload = await apiGet<Paginated<BacktestRunDto>>(`/backtest/?page_size=${limit}`)
  return payload.results
}

// The running-runs read behind `/processes`. `status` is matched server-side (the
// endpoint upper-cases it), so a page that asked for RUNNING never receives a list it
// has to filter itself and then wonder whether it saw all of them.
export async function fetchBacktestRunsByStatus(
  status: string,
  limit = 50,
): Promise<Paginated<BacktestRunDto>> {
  return await apiGet<Paginated<BacktestRunDto>>(
    `/backtest/?status=${encodeURIComponent(status)}&page_size=${limit}`,
  )
}

export async function fetchBacktestTrades(runId: number): Promise<BacktestTradeDto[]> {
  return await apiGet<BacktestTradeDto[]>(`/backtest/${runId}/trades/`)
}

export async function fetchBacktestComparisonCurve(
  runId: number,
  extraCompareRunIds: number[] = [],
): Promise<BacktestComparisonPayloadDto> {
  const params = new URLSearchParams()
  for (const extraRunId of new Set(extraCompareRunIds)) {
    if (Number.isInteger(extraRunId) && extraRunId > 0) {
      params.append('extra_compare_run_id', String(extraRunId))
    }
  }
  const query = params.toString()
  return await apiGet<BacktestComparisonPayloadDto>(`/backtest/${runId}/comparison_curve/${query ? `?${query}` : ''}`)
}

export async function createBacktestRun(payload: BacktestCreatePayload): Promise<BacktestRunDto> {
  return await apiPost<BacktestRunDto>('/backtest/', payload)
}

export async function pauseBacktestRun(runId: number): Promise<BacktestRunActionResponseDto> {
  return await apiPost<BacktestRunActionResponseDto>(`/backtest/${runId}/pause/`, {})
}

export async function resumeBacktestRun(runId: number): Promise<BacktestRunActionResponseDto> {
  return await apiPost<BacktestRunActionResponseDto>(`/backtest/${runId}/resume/`, {})
}

export async function restartBacktestRun(runId: number): Promise<BacktestRunActionResponseDto> {
  return await apiPost<BacktestRunActionResponseDto>(`/backtest/${runId}/restart/`, {})
}

export async function deleteBacktestRun(runId: number): Promise<BacktestRunActionResponseDto | null> {
  return await apiDelete<BacktestRunActionResponseDto>(`/backtest/${runId}/`)
}

export async function fetchAssetBySymbol(symbol: string): Promise<AssetDto | null> {
  const payload = await apiGet<Paginated<AssetDto>>(`/assets/?search=${encodeURIComponent(symbol)}&page_size=20`)
  const exact = payload.results.find((x) => x.symbol === symbol)
  return exact ?? payload.results[0] ?? null
}

export async function fetchAssets(limit = 200, search = ''): Promise<AssetDto[]> {
  const query = search ? `&search=${encodeURIComponent(search)}` : ''
  const payload = await apiGet<Paginated<AssetDto>>(`/assets/?page_size=${limit}${query}`)
  return payload.results
}

export async function fetchOhlcvByAsset(assetId: number, limit = 120): Promise<OhlcvDto[]> {
  const pageSize = Math.min(Math.max(limit, 1), 1000)
  const baseUrl = `${API_BASE}/ohlcv/?asset=${assetId}&ordering=-date&page_size=${pageSize}`

  const getPage = async (url: string): Promise<Paginated<OhlcvDto>> => {
    const response = await fetch(url, { headers: JSON_HEADERS })
    if (!response.ok) {
      throw await toApiRequestError(response, 'API request failed')
    }
    return (await response.json()) as Paginated<OhlcvDto>
  }

  const first = await getPage(baseUrl)
  const rows: OhlcvDto[] = [...first.results]

  // Once `count` is known the remaining pages are independent, so request them
  // together instead of walking `next` one round trip at a time. Promise.all
  // preserves order, and each page is ordered -date, so the result stays
  // newest-first exactly as the serial version produced it.
  const total = typeof first.count === 'number' ? first.count : rows.length
  const wanted = Math.min(total, limit)
  const totalPages = Math.ceil(wanted / pageSize)
  let nextUrl: string | null = first.next ?? null
  if (totalPages > 1) {
    const rest = await Promise.all(
      Array.from({ length: totalPages - 1 }, (_, index) => getPage(`${baseUrl}&page=${index + 2}`)),
    )
    for (const page of rest) {
      rows.push(...page.results)
    }
    nextUrl = rest[rest.length - 1]?.next ?? null
  }

  // `count` and `page_size` normally pin the page count exactly. If a page still
  // came back short, fall back to walking `next` rather than silently returning
  // truncated chart history.
  while (nextUrl && rows.length < wanted) {
    const page = await getPage(nextUrl)
    rows.push(...page.results)
    nextUrl = page.next
  }

  return rows.slice(0, limit)
}

export async function fetchPredictionBySymbol(symbol: string): Promise<PredictionStockDto | null> {
  try {
    return await apiGet<PredictionStockDto>(`/prediction/${encodeURIComponent(symbol)}/`)
  } catch {
    return null
  }
}

export async function fetchModelVersions(modelType?: string, limit = 30): Promise<ModelVersionDto[]> {
  const query = modelType ? `&model_type=${encodeURIComponent(modelType)}` : ''
  const payload = await apiGet<Paginated<ModelVersionDto>>(`/prediction-model-versions/?page_size=${limit}${query}`)
  return payload.results
}

export async function fetchLightGBMModels(limit = 30, horizonDays?: number): Promise<LightGBMModelArtifactDto[]> {
  const query = horizonDays ? `&horizon_days=${horizonDays}` : ''
  const payload = await apiGet<Paginated<LightGBMModelArtifactDto>>(`/lightgbm-models/?page_size=${limit}${query}`)
  return payload.results
}

export async function fetchLightGBMPredictionBySymbol(symbol: string): Promise<LightGBMPredictionStockDto | null> {
  try {
    return await apiGet<LightGBMPredictionStockDto>(`/lightgbm-predictions/${encodeURIComponent(symbol)}/`)
  } catch {
    return null
  }
}

export async function fetchLightGBMFeatureImportanceTrends(horizonDays?: number, limitModels = 5, topN = 10): Promise<FeatureImportanceTrendResponseDto> {
  const params = new URLSearchParams({
    limit_models: String(limitModels),
    top_n: String(topN),
  })
  if (horizonDays) {
    params.set('horizon_days', String(horizonDays))
  }
  return apiGet<FeatureImportanceTrendResponseDto>(`/lightgbm-models/feature-importance-trends/?${params.toString()}`)
}

export async function fetchEnsembleWeights(limit = 30): Promise<EnsembleWeightSnapshotDto[]> {
  const payload = await apiGet<Paginated<EnsembleWeightSnapshotDto>>(`/ensemble-weights/?page_size=${limit}`)
  return payload.results
}

export interface EtfUniverseDto {
  id: number
  ts_code: string
  symbol: string
  name: string
  fund_type: string
  invest_type: string
  benchmark: string
  management: string
  custodian: string
  list_date: string | null
  delist_date: string | null
  first_trade_date: string | null
  effective_list_date: string | null
  status: string
  is_active: boolean
  is_rankable: boolean
  category: string
  sub_category: string
  m_fee: number | string | null
  c_fee: number | string | null
  metadata: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface EtfDailyDto {
  id: number
  etf: number
  etf_ts_code: string
  etf_name: string
  date: string
  open: number | string | null
  high: number | string | null
  low: number | string | null
  close: number | string | null
  adj_close: number | string | null
  volume: number | string | null
  amount: number | string | null
  adj_factor: number | string | null
}

export interface EtfRankingDto {
  ts_code: string
  name: string
  score: number
  rank: number
  category: string
}

export interface EtfSelectedEtfDto {
  ts_code: string
  name: string
  weight: number
  reason: string
}

export interface EtfSignalDto {
  id: number
  date: string
  signal_type: string
  model_type: string
  rankings?: EtfRankingDto[]
  selected_etfs: EtfSelectedEtfDto[]
  defensive_allocation: number | string | null
  defensive_asset: string | null
  // A free-form tag (`rule-v1:mom60-score`) once the model registry has a version to
  // stamp, `null` for a RULE signal built before that, and a number for anything that
  // still carries the old numeric pk -- the page renders it verbatim rather than
  // arithmetic, so the union is honest about all three shapes.
  model_version: string | number | null
  benchmark_return_20d: number | string | null
  max_positions: number
  metadata: Record<string, unknown>
  created_at: string
  updated_at: string
}

// `signal_date` is the data as-of date, i.e. the cut of the feature snapshot the signal
// was built from -- not the wall-clock moment the row was written, which is what
// `created_at` on the signal itself carries. The freshness endpoint is the only place
// that says how many sessions that as-of date trails the newest eligible snapshot, so
// it is the only place that can tell an operator whether the card is still actionable.
export interface EtfSignalFreshnessDto {
  signal_date: string | null
  latest_snapshot_date: string | null
  latest_bar_date: string | null
  lag_sessions: number | null
  is_stale: boolean
  model_version: string | null
  // The newest attempt, whatever it concluded. A REFUSED/FAILED row here is the evidence
  // that the job ran and could not answer, which `signal_date` alone cannot show.
  last_attempt: {
    date: string | null
    signal_type: string
    outcome: string
    reason_code: string
    message: string
    created_at: string
  } | null
  // A feed defect (benchmark or feature lag) that is still true for the newest bar. It is
  // separate from `is_stale`, which compares the signal to the newest snapshot.
  feed_stale: {
    date: string
    reason_code: string
    message: string
    created_at: string
  } | null
}

// One rankable money-market ETF, i.e. a candidate defensive asset. `avg_amount_20d` is
// the 20-day notional turnover in yuan that the workbench shows next to the code, so the
// operator can see for themselves why a 0.01亿/day fund is a poor place to park the
// defensive sleeve; `eligible` is whether it clears the server's liquidity floor.
export interface EtfDefensiveAssetDto {
  ts_code: string
  name: string
  avg_amount_20d: number | string | null
  eligible: boolean
  min_avg_amount_yuan: number | string | null
}

export interface EtfPositionDto {
  id: number
  signal: number | null
  signal_date: string | null
  etf: number
  etf_ts_code: string
  etf_name: string
  entry_date: string
  exit_date: string | null
  entry_price: number | string | null
  exit_price: number | string | null
  weight: number | string | null
  shares: number | null
  pnl: number | string | null
  return_pct: number | string | null
  status: string
  // Empty while OPEN. The daily ledger writes DISPLACED_BY_SIGNAL when a newer signal
  // of the same type no longer selects the fund and the leg is closed at that session.
  exit_reason: string
  metadata: Record<string, unknown>
  created_at: string
}

export interface EtfBacktestDto {
  id: number
  name: string
  status: string
  // The two fields that tell the workbench a RUNNING row is advancing rather than
  // winding down: the intent the engine reads at a chunk boundary, and whether the
  // row's own Celery task is still alive. `task_state` is '' for any non-RUNNING row.
  pending_control_action: string
  task_state: string
  task_age_seconds: number | null
  has_stale_task_owner: boolean
  start_date: string
  end_date: string
  rebalance_frequency: string
  max_positions: number
  momentum_lookback: number
  defensive_asset: string
  absolute_momentum_filter: boolean
  weighting: string
  initial_capital: number
  commission_rate: number | string
  min_commission: number | string
  slippage: number | string
  liquidity_floor_multiple: number | string
  model_type: string
  walk_forward_steps: number
  benchmark_code: string
  total_return: number | string | null
  annualized_return: number | string | null
  max_drawdown: number | string | null
  sharpe_ratio: number | string | null
  calmar_ratio: number | string | null
  win_rate: number | string | null
  turnover_annual: number | string | null
  alpha_vs_benchmark: number | string | null
  beta_vs_benchmark: number | string | null
  information_ratio: number | string | null
  benchmark_return: number | string | null
  total_fees: number | string | null
  equity_curve?: Array<Record<string, unknown>>
  trade_log?: Array<Record<string, unknown>>
  parameters: Record<string, unknown>
  report?: Record<string, unknown>
  error_message: string
  started_at: string | null
  completed_at: string | null
  created_at: string
  updated_at: string
}

export interface EtfComparisonRunDto {
  id: number
  name: string
  status: string
  start_date: string
  end_date: string
  initial_capital: number
  model_type: string
  benchmark_code: string
}

export interface EtfComparisonPayloadDto {
  run: EtfComparisonRunDto
  series: BacktestComparisonSeriesDto[]
  compare_target: BacktestComparisonTargetDto | null
  available_series_keys: string[]
  message: string | null
}

export interface EtfUniverseQuery {
  page?: number
  pageSize?: number
  search?: string
  category?: string
  isRankable?: boolean
}

// The five keys `/etf/backtests/` will actually re-order by; anything else the
// server silently falls back to `-created_at`, so the union keeps a typo from
// looking like a working sort.
export type EtfBacktestSort = 'alpha' | 'sharpe' | 'return' | 'drawdown' | 'created'

export interface EtfBacktestQuery {
  limit?: number
  page?: number
  sort?: EtfBacktestSort
  status?: string
  modelType?: string
  frequency?: string
  weighting?: string
  name?: string
}

// Mirrors the writable subset of `ETFRotationBacktestSerializer`. The fee knobs,
// `walk_forward_steps` and `benchmark_code` are read-only server-side, so they are
// deliberately absent -- sending one would 400 or be dropped, never honoured.
export interface EtfBacktestCreatePayload {
  name: string
  start_date: string
  end_date: string
  rebalance_frequency: 'WEEKLY' | 'BIWEEKLY' | 'MONTHLY' | 'TRIGGER'
  max_positions: number
  momentum_lookback: number
  absolute_momentum_filter: boolean
  weighting: 'equal' | 'score'
  dedup_track_index?: boolean
  max_per_category?: number
  // Omitted rather than blanked: the column defaults on the server are the tuned
  // numbers, and restating them here would silently unfollow a settings change.
  defensive_asset?: string
  initial_capital?: number
  model_type?: 'RULE'
}

// The ETF metrics are stored as fractions, so every percentage a page shows goes
// through here; a Dto field must never be pre-multiplied.
export function fmtPct(value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === '') {
    return '—'
  }
  const parsed = Number(value)
  if (!Number.isFinite(parsed)) {
    return '—'
  }
  return `${(parsed * 100).toFixed(2)}%`
}

export async function fetchEtfUniverse(query: EtfUniverseQuery = {}): Promise<Paginated<EtfUniverseDto>> {
  const params = new URLSearchParams({ page_size: String(query.pageSize ?? 20) })
  if (query.page) {
    params.set('page', String(query.page))
  }
  if (query.search) {
    params.set('search', query.search)
  }
  if (query.category) {
    params.set('category', query.category)
  }
  if (query.isRankable !== undefined) {
    params.set('is_rankable', query.isRankable ? 'true' : 'false')
  }
  return await apiGet<Paginated<EtfUniverseDto>>(`/etf/universe/?${params.toString()}`)
}

export async function fetchEtfDailyByTsCode(tsCode: string, limit = 120): Promise<EtfDailyDto[]> {
  const pageSize = Math.min(Math.max(limit, 1), 1000)
  const baseUrl = `/etf/daily/?ts_code=${encodeURIComponent(tsCode)}&page_size=${pageSize}`
  const rows: EtfDailyDto[] = []
  let page = 1
  while (rows.length < limit) {
    const payload = await apiGet<Paginated<EtfDailyDto>>(`${baseUrl}&page=${page}`)
    rows.push(...payload.results)
    if (!payload.next || !payload.results.length) {
      break
    }
    page += 1
  }
  return rows.slice(0, limit)
}

export async function fetchEtfLatestSignal(modelType?: string): Promise<EtfSignalDto | null> {
  const query = modelType ? `?model_type=${encodeURIComponent(modelType)}` : ''
  try {
    return await apiGet<EtfSignalDto>(`/etf/signals/latest/${query}`)
  } catch {
    return null
  }
}

// Mirrors `fetchEtfLatestSignal`'s swallow-to-null: with no signal row there is no
// as-of date to compare against, so "unknown freshness" is the honest answer and the
// card must not turn a 404 into a load error.
export async function fetchEtfSignalFreshness(): Promise<EtfSignalFreshnessDto | null> {
  try {
    return await apiGet<EtfSignalFreshnessDto>('/etf/signals/freshness/')
  } catch {
    return null
  }
}

// Not every signal has a rankable money-market ETF on board, and the endpoint answers a
// bare `results` list rather than a full DRF page, so a missing key is an empty menu --
// the workbench keeps its free-text escape hatch for exactly that case.
export async function fetchEtfDefensiveAssets(): Promise<EtfDefensiveAssetDto[]> {
  const payload = await apiGet<{ results?: EtfDefensiveAssetDto[] }>('/etf/defensive_assets/')
  return payload.results ?? []
}

export async function fetchEtfSignals(limit = 10): Promise<EtfSignalDto[]> {
  const payload = await apiGet<Paginated<EtfSignalDto>>(`/etf/signals/?page_size=${limit}`)
  return payload.results
}

export async function fetchEtfOpenPositions(limit = 50): Promise<EtfPositionDto[]> {
  const payload = await apiGet<Paginated<EtfPositionDto>>(
    `/etf/positions/?status=OPEN&ordering=-entry_date&page_size=${limit}`,
  )
  return payload.results
}

// Realised history, newest first by entry date (the endpoint's ordering). The ledger card
// sums `pnl` over these rows only, so an OPEN leg's mark can never leak into the track record.
export async function fetchEtfClosedPositions(limit = 20): Promise<EtfPositionDto[]> {
  const payload = await apiGet<Paginated<EtfPositionDto>>(
    `/etf/positions/?status=CLOSED&page_size=${limit}`,
  )
  return payload.results
}

export async function fetchEtfBacktests(query: EtfBacktestQuery = {}): Promise<Paginated<EtfBacktestDto>> {
  const params = new URLSearchParams({ page_size: String(query.limit ?? 20) })
  if (query.page) {
    params.set('page', String(query.page))
  }
  if (query.sort) {
    params.set('sort', query.sort)
  }
  if (query.status) {
    params.set('status', query.status)
  }
  if (query.modelType) {
    params.set('model_type', query.modelType)
  }
  if (query.frequency) {
    params.set('rebalance_frequency', query.frequency)
  }
  if (query.weighting) {
    params.set('weighting', query.weighting)
  }
  if (query.name) {
    params.set('name', query.name)
  }
  return await apiGet<Paginated<EtfBacktestDto>>(`/etf/backtests/?${params.toString()}`)
}

export async function fetchEtfBacktest(runId: number): Promise<EtfBacktestDto> {
  return await apiGet<EtfBacktestDto>(`/etf/backtests/${runId}/`)
}

// A new run answers 202 with the *list* serializer, so the body carries no `report`
// and therefore no cursor -- progress arrives on the next detail poll. A duplicate
// in-flight fingerprint answers 200 with the existing row instead of a second copy.
export async function createEtfBacktest(payload: EtfBacktestCreatePayload): Promise<EtfBacktestDto> {
  return await apiPost<EtfBacktestDto>('/etf/backtests/', payload)
}

// The lifecycle actions answer `{'message', 'id'}`, not serializer output, so the
// message is the client's only notice that pause/restart/delete is an *intent* that
// lands at the next chunk boundary rather than an accomplished fact.
export async function pauseEtfBacktest(runId: number): Promise<BacktestRunActionResponseDto> {
  return await apiPost<BacktestRunActionResponseDto>(`/etf/backtests/${runId}/pause/`, {})
}

export async function resumeEtfBacktest(runId: number): Promise<BacktestRunActionResponseDto> {
  return await apiPost<BacktestRunActionResponseDto>(`/etf/backtests/${runId}/resume/`, {})
}

// The server registers `/rerun/` and `/restart/` on the same handler, so the client has one
// restart action rather than two buttons that cannot be told apart.
export async function restartEtfBacktest(runId: number): Promise<BacktestRunActionResponseDto> {
  return await apiPost<BacktestRunActionResponseDto>(`/etf/backtests/${runId}/restart/`, {})
}

export async function deleteEtfBacktest(runId: number): Promise<BacktestRunActionResponseDto | null> {
  return await apiDelete<BacktestRunActionResponseDto>(`/etf/backtests/${runId}/`)
}

export async function fetchEtfComparisonCurve(
  runId: number,
  extraIds: number[] = [],
): Promise<EtfComparisonPayloadDto> {
  const params = new URLSearchParams()
  const clean = [...new Set(extraIds)].filter((id) => Number.isInteger(id) && id > 0)
  if (clean.length) {
    params.set('extra_ids', clean.join(','))
  }
  const query = params.toString()
  return await apiGet<EtfComparisonPayloadDto>(`/etf/backtests/${runId}/comparison_curve/${query ? `?${query}` : ''}`)
}

export interface DateContractAssetDto {
  key: string
  raw_data_from: string | null
  training_start: string
  backtest_start: string
}

export interface DateContractDto {
  escape_hatch_flag: string
  note: string
  asset_classes: DateContractAssetDto[]
}

export interface DataExtentRowDto {
  label: string
  model: string
  field: string
  earliest: string | null
  latest: string | null
  rows_estimate: number | null
  note: string
}

export interface ThresholdDto {
  key: string
  label: string
  value: number
  unit: string
  source: string
  configured_in: string
  trainers?: string[]
}

export interface EtfCoverageDto {
  listed_funds: number
  funds_with_first_trade_date: number
  earliest_first_trade_date: string | null
  latest_first_trade_date: string | null
  eligible_on_latest_snapshot: number
}

export interface DataLimitsDto {
  datasets: DataExtentRowDto[]
  etf_coverage: EtfCoverageDto
  thresholds: ThresholdDto[]
  max_positions: ThresholdDto
  generated_at: string
  contract: DateContractDto
}

export async function fetchDateContract(): Promise<DateContractDto> {
  return await apiGet<DateContractDto>('/system/date-contract/')
}

// The dashboard's stock summary lists today's signal events. `days=1` is the same
// window the summary endpoint counts over, so the table and the KPI agree.
type RecentSignalPage = Paginated<SignalEventDto>

export async function fetchRecentSignals(days = 1): Promise<SignalEventDto[]> {
  const page = await apiGet<RecentSignalPage>(`/signals/recent/?days=${days}&page_size=50`)
  return page.results ?? []
}

export async function fetchDataLimits(): Promise<DataLimitsDto> {
  return await apiGet<DataLimitsDto>('/system/data-limits/')
}

// --- System freshness -------------------------------------------------------
//
// `GET /system/freshness/` is computed on read by `apps/analytics/freshness.py`
// and cached for `STOCK_FRESHNESS_CACHE_SECONDS` (900 s). One entry per domain,
// in a stable order; `status` is the whole point of the endpoint, so it is a
// union rather than a bare string.

export type FreshnessStatus = 'ok' | 'stale' | 'missing' | 'not_due' | 'unknown'

export interface FreshnessDomainDto {
  key: string
  label: string
  // The newest stored watermark; `null` when the domain has no rows at all.
  latest: string | null
  // The session the watermark should be level with (iso date), `null` only when
  // the calendar itself could not answer.
  expected: string | null
  // Sessions behind `expected`. For `macro` this is natural days, not sessions.
  lag_sessions: number | null
  stale_after_sessions: number
  status: FreshnessStatus
  // '' when the domain is healthy; otherwise a stable code (`ohlcv_lag`,
  // `prediction_truncated`, ...). `unknown` verdicts carry `probe_failed` or
  // `calendar_unknown`.
  reason_code: string
  // `HH:MM` Beijing wall-clock slot the domain is expected by; `null` for the
  // age-based `macro` domain, which has no clock entry.
  due_time: string | null
  // The instant `due_time` refers to for this report's `expected` session (iso
  // datetime with the +08:00 offset); `null` when there is no slot. Display-only
  // metadata: the panel renders `due_time` because it has no fixed-timezone helper.
  due_at: string | null
  // The beat entry that writes the domain; `null` only for `macro`.
  beat_entry: string | null
  // Free-form per-domain evidence; `etf_signal` carries `model_version` and
  // `last_attempt`, the two prediction domains carry a coverage block.
  detail: Record<string, unknown>
}

export interface FreshnessReportDto {
  generated_at: string
  as_of: string
  domains: FreshnessDomainDto[]
}

export async function fetchSystemFreshness(): Promise<FreshnessReportDto> {
  return await apiGet<FreshnessReportDto>('/system/freshness/')
}

// --- Scheduled work and worker activity -------------------------------------
//
// `system/schedule/` is a 48-hour forecast of the beat table (cached 300 s
// server-side): one row per enabled `PeriodicTask`, with the occurrences folded
// into a count plus at most `occurrence_limit` instants. `system/celery-active/`
// is the one broker read in the API: it degrades to `{available: false, reason}`
// instead of failing, and its own payload lists what it cannot see.

export interface BeatForecastEntryDto {
  name: string
  task: string
  // The row's schedule rendered by celery, for a reader who wants the rule itself.
  schedule: string
  // True when the occurrences were enumerated from a crontab; false when the row
  // fell back to `is_due` (interval/clocked) and the list is empty.
  predicted: boolean
  never_ran: boolean
  last_run_at: string | null
  // ISO-8601 with an offset, or `null` when nothing can be predicted.
  next_fire: string | null
  occurrence_count: number
  occurrences: string[]
  occurrences_truncated: boolean
}

export interface BeatForecastDto {
  window: { start: string; end: string; hours: number }
  generated_at: string
  occurrence_limit: number
  total_occurrences: number
  entries: BeatForecastEntryDto[]
}

export async function fetchBeatForecast(): Promise<BeatForecastDto> {
  return await apiGet<BeatForecastDto>('/system/schedule/')
}

export interface CeleryActiveTaskDto {
  id: string
  name: string
  queue: string | null
  // Epoch seconds as celery reports it, or `null` when the worker omitted it.
  time_start: number | null
}

export interface CeleryActiveWorkerDto {
  name: string
  tasks: CeleryActiveTaskDto[]
}

// `available: false` is a documented answer, not an error: the broker is on the
// NAS and its socket drops. The optional fields are only present when available.
export interface CeleryActiveDto {
  available: boolean
  reason?: string
  workers?: CeleryActiveWorkerDto[]
  queues?: string[]
  task_count?: number
  limits?: string[]
  generated_at?: string
}

// `refresh` bypasses the server-side 30 s cache so the page's manual button really
// probes the broker instead of replaying the previous answer.
export async function fetchCeleryActive(options: { refresh?: boolean } = {}): Promise<CeleryActiveDto> {
  const query = options.refresh ? '?refresh=1' : ''
  return await apiGet<CeleryActiveDto>(`/system/celery-active/${query}`)
}

// --- Backfill (catch-up) ----------------------------------------------------
//
// `CatchUpRun` audit rows, the zero-quota gap survey, the series registry, and
// the bounded trigger. The survey is memoised server-side for
// `CATCHUP_SURVEY_CACHE_SECONDS`; its `as_of`/`generated_at` describe when the
// verdicts were computed, `served_at` is the request instant, and `cached` says
// whether the payload was reused.

export interface CatchUpRunDto {
  id: number
  series: string
  triggered_by: string
  outcome: string
  cause: string
  gap_start: string | null
  gap_end: string | null
  repaired_dates: string[]
  units_done: number
  units_remaining: number
  estimated_calls: number
  detail: string
  started_at: string | null
  finished_at: string | null
}

export interface CatchUpRunsQuery {
  page?: number
  pageSize?: number
  series?: string
  outcome?: string
  triggeredBy?: string
}

// One survey verdict. `units_remaining` is `null` for `PROBE_FAILED` -- the
// detector raised, so the count is unknown rather than zero, and a page that
// rendered 0 would be claiming completeness from an exception.
export interface CatchUpGapEntryDto {
  series: string
  priority: number
  layer: string
  depends_on: string[]
  outcome: string
  gap_start: string | null
  gap_end: string | null
  units_remaining: number | null
  estimated_calls: number
  detail: string
}

export interface CatchUpGapSurveyDto {
  as_of: string
  generated_at: string
  served_at: string
  cached: boolean
  lock_holder: string | null
  domains: CatchUpGapEntryDto[]
}

export interface CatchUpSeriesDto {
  name: string
  priority: number
  layer: string
  depends_on: string[]
  cost_shape: string
  calls_per_unit: number
  detector_class: string
  beat_task_name: string | null
  // Always present; `null` for a series whose cost does not scale with the asset
  // count, so it has no share of the run budget to ration.
  max_calls_per_run: number | null
}

// 202 body. The budgets are the effective ones after the server-side clamp,
// not what a caller asked for.
export interface CatchUpTriggerDto {
  task_id: string | null
  max_calls: number
  max_seconds: number
}

// `GET /catchup/runs/current/` -- the pass in flight, as evidence only. There is
// deliberately no percentage and no task id: the deadline is process-private, the
// lock TTL is re-armed by every provider call, and the cold-start pass is not a
// Celery task. `progress` is the tail of rows the current holder has written, not
// a fraction of the work, so it must never be rendered as one.
export interface CatchUpCurrentProgressDto {
  series: string
  priority: number | null
  outcome: string
  units_done: number
  units_remaining: number
  estimated_calls: number
  finished_at: string | null
}

export interface CatchUpCurrentSeriesDto {
  series: string
  priority: number | null
  // The registry in priority order, so the page can show which position the newest
  // evidence row has reached without inventing a share of it.
  sequence: string[]
}

export interface CatchUpBudgetDto {
  max_calls: number
  max_seconds: number
  lock_seconds: number
}

export interface CatchUpCurrentPassDto {
  in_flight: boolean
  lock_holder: string | null
  progress: CatchUpCurrentProgressDto[]
  current_series: CatchUpCurrentSeriesDto | null
  budget: CatchUpBudgetDto
  // ISO-8601 with an offset, or `null` when the beat entry is missing, disabled or
  // has never run.
  next_beat_fire: string | null
  generated_at: string
}

export async function fetchCatchUpCurrent(): Promise<CatchUpCurrentPassDto> {
  return await apiGet<CatchUpCurrentPassDto>('/catchup/runs/current/')
}

export interface CatchUpTriggerBody {
  max_calls?: number
  max_seconds?: number
}

export async function fetchCatchUpRuns(query: CatchUpRunsQuery = {}): Promise<Paginated<CatchUpRunDto>> {
  const params = new URLSearchParams({ page_size: String(query.pageSize ?? 50) })
  if (query.page) {
    params.set('page', String(query.page))
  }
  if (query.series) {
    params.set('series', query.series)
  }
  if (query.outcome) {
    params.set('outcome', query.outcome)
  }
  if (query.triggeredBy) {
    params.set('triggered_by', query.triggeredBy)
  }
  return await apiGet<Paginated<CatchUpRunDto>>(`/catchup/runs/?${params.toString()}`)
}

export async function fetchCatchUpGaps(): Promise<CatchUpGapSurveyDto> {
  return await apiGet<CatchUpGapSurveyDto>('/catchup/runs/gaps/')
}

export async function fetchCatchUpSeries(): Promise<CatchUpSeriesDto[]> {
  return await apiGet<CatchUpSeriesDto[]>('/catchup/series/')
}

// The 409 (a pass is already running) and the 429 (the 6/hour scope) arrive as
// `ApiRequestError` with their status intact; the page tells the three outcomes
// apart by status rather than by parsing the message.
export async function triggerCatchUp(body: CatchUpTriggerBody = {}): Promise<CatchUpTriggerDto> {
  return await apiPost<CatchUpTriggerDto>('/catchup/runs/trigger/', body)
}

// --- Stock simulated ledger -------------------------------------------------

export interface StockPositionDto {
  id: number
  signal: number | null
  asset: number
  asset_symbol: string
  asset_name: string
  entry_date: string
  exit_date: string | null
  entry_price: string
  exit_price: string | null
  weight: number
  shares: number | null
  pnl: number | null
  return_pct: number | null
  status: string
  exit_reason: string
  metadata: Record<string, unknown>
  created_at: string
}

export interface StockSelectionSignalDto {
  id: number
  date: string
  driver: string
  horizon_days: number
  rankings: Array<Record<string, unknown>>
  selected_assets: Array<Record<string, unknown>>
  model_version: string
  max_positions: number
  metadata: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface StockLedgerConfigDto {
  driver: string
  horizon_days: number
  rank_metric: string
  top_n: number
  min_up_probability: number
  max_positions: number
  capital_base: number
  exit_mode: string
  holding_period_days: number
  stop_loss_pct: number | null
  take_profit_pct: number | null
  enable_stop_target_exit: boolean
  commission_rate_per_mille: number
  commission_min: number
  stamp_duty_rate_per_mille: number
  transfer_fee_rate_per_mille: number
  revision: number
  updated_at: string
}

type StockPositionPage = Paginated<StockPositionDto>

export async function fetchStockPositions(status = 'OPEN', limit = 50): Promise<StockPositionDto[]> {
  const payload = await apiGet<StockPositionPage>(`/stock/positions/?status=${status}&page_size=${limit}`)
  return payload.results
}

export async function fetchStockLatestSignal(): Promise<StockSelectionSignalDto | null> {
  const payload = await apiGetSafe<StockSelectionSignalDto | { detail: string }>(
    '/stock/signals/latest/',
    { detail: 'No stock selection signal yet.' },
  )
  return 'date' in payload ? payload : null
}

export async function fetchStockLedgerConfig(): Promise<StockLedgerConfigDto> {
  return await apiGet<StockLedgerConfigDto>('/stock/ledger-config/')
}

export async function saveStockLedgerConfig(payload: Record<string, unknown>): Promise<StockLedgerConfigDto> {
  return await apiPost<StockLedgerConfigDto>('/stock/ledger-config/', payload)
}

// --- ETF per-fund detail ----------------------------------------------------

type EtfUniversePage = Paginated<EtfUniverseDto>
type EtfFeaturePage = Paginated<Record<string, unknown>>
type EtfPositionPage = Paginated<EtfPositionDto>

export async function fetchEtfUniverseByCode(tsCode: string): Promise<EtfUniverseDto | null> {
  const payload = await apiGet<EtfUniversePage>(
    `/etf/universe/?ts_code=${encodeURIComponent(tsCode)}&page_size=1`,
  )
  return payload.results[0] ?? null
}

export async function fetchEtfFeaturesByCode(tsCode: string, limit = 5): Promise<Array<Record<string, unknown>>> {
  const payload = await apiGet<EtfFeaturePage>(
    `/etf/features/?ts_code=${encodeURIComponent(tsCode)}&page_size=${limit}`,
  )
  return payload.results
}

export async function fetchEtfPositionsByCode(tsCode: string, limit = 20): Promise<EtfPositionDto[]> {
  const payload = await apiGet<EtfPositionPage>(
    `/etf/positions/?ts_code=${encodeURIComponent(tsCode)}&page_size=${limit}`,
  )
  return payload.results
}

// --- 模拟持仓: replay + live ledger -----------------------------------------

export interface YearlyReturnRowDto {
  year: number
  start_date: string
  end_date: string
  book_return: number | null
  benchmark_return: number | null
  excess: number | null
  partial: boolean
}

export interface YearlyReturnsPayloadDto {
  run_id: number
  window?: { start: string; end: string }
  benchmark_code?: string | null
  yearly: YearlyReturnRowDto[]
  message: string | null
}

export interface LiveEquityBookDto {
  asset: string
  scope: string
  inception: string | null
  end_date: string | null
  capital_base: number
  unpriced_legs: number
}

export interface LiveEquityStatsDto {
  closed_count: number
  open_count: number
  win_rate: number | null
  mean_return: number | null
  realised_pnl: number | null
  open_market_value: number | null
  open_unrealised_pnl: number | null
  equity_end: number | null
  total_return: number | null
  annualized_return: number | null
  max_drawdown: number | null
  sharpe_ratio: number | null
  alpha_annualized: number | null
  beta: number | null
  benchmark_return: number | null
  excess_return: number | null
  total_fees: number | null
  cash_end: number | null
  deployed_pct: number | null
  unpriced_legs: number
}

export interface LiveEquityPayloadDto {
  book: LiveEquityBookDto
  series: BacktestComparisonSeriesDto[]
  available_series_keys: string[]
  compare_target: BacktestComparisonTargetDto | null
  message: string | null
  yearly: YearlyReturnRowDto[]
  stats: LiveEquityStatsDto
  open_positions: Array<Record<string, unknown>>
}

export interface ReplayPresetSourceDto {
  kind: string
  run_id?: number
  signal_id?: number
  date?: string
  name?: string
  status?: string
  signal_type?: string
  model_type?: string
}

export interface ReplayConfigDto {
  asset: string
  preset_source: ReplayPresetSourceDto | null
  preset_parameters: Record<string, unknown> | null
  defaults: { initial_capital: number; start_date: string; end_date: string }
  benchmark_code: string
  default_run_id: number | null
  date_contract_floor: string
  live_capital_base: number
  message: string | null
}

export async function fetchBacktestRun(runId: number): Promise<BacktestRunDto> {
  return await apiGet<BacktestRunDto>(`/backtest/${runId}/`)
}

export async function fetchBacktestYearlyReturns(runId: number): Promise<YearlyReturnsPayloadDto> {
  return await apiGet<YearlyReturnsPayloadDto>(`/backtest/${runId}/yearly_returns/`)
}

export async function fetchEtfYearlyReturns(runId: number): Promise<YearlyReturnsPayloadDto> {
  return await apiGet<YearlyReturnsPayloadDto>(`/etf/backtests/${runId}/yearly_returns/`)
}

export async function fetchEtfLiveEquityCurve(): Promise<LiveEquityPayloadDto> {
  return await apiGet<LiveEquityPayloadDto>('/etf/positions/equity_curve/')
}

export async function fetchStockLiveEquityCurve(): Promise<LiveEquityPayloadDto> {
  return await apiGet<LiveEquityPayloadDto>('/stock/positions/equity_curve/')
}

export async function fetchEtfReplayConfig(): Promise<ReplayConfigDto> {
  return await apiGet<ReplayConfigDto>('/etf/backtests/replay_config/')
}

export async function fetchStockReplayConfig(): Promise<ReplayConfigDto> {
  return await apiGet<ReplayConfigDto>('/backtest/replay_config/')
}
