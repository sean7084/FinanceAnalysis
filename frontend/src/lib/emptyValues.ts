import type {
  EtfBacktestDto,
  EtfPositionDto,
  EtfRankingDto,
  EtfSignalDto,
  EtfSignalFreshnessDto,
  EtfUniverseDto,
} from './api'

// Module scope so the "nothing loaded yet" values keep one identity; a fresh `[]`
// per render would recompute any memo that lists one as a dependency.
export const EMPTY_SIGNAL: EtfSignalDto | null = null
export const EMPTY_FRESHNESS: EtfSignalFreshnessDto | null = null
export const EMPTY_POSITIONS: EtfPositionDto[] = []
export const EMPTY_RUNS: EtfBacktestDto[] = []
export const EMPTY_RANKINGS: EtfRankingDto[] = []
export const EMPTY_UNIVERSE_ROWS: EtfUniverseDto[] = []
export const EMPTY_SIGNALS: EtfSignalDto[] = []
export const EMPTY_OBJECT: Record<string, unknown> = {}
