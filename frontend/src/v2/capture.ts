import type { Run } from '../types'
import type { CaptureScope, RunCaptureKind } from './types'

export function captureFilters(scope?: CaptureScope) {
  return scope ? { capture_id: scope.receipt.capture_id, capture_kind: scope.kind } : {}
}

export function runSourceLabel(source?: Run['source_type'], capture?: RunCaptureKind | null) {
  if (capture === 'FAULT_INJECTED') return '故障注入'
  if (capture === 'RESAMPLED') return '重采样'
  if (capture === 'MEASURED' || source === 'REAL') return '实测'
  return source === 'SIMULATED' ? '模拟运行' : '—'
}
