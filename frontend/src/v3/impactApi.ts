import type { Envelope } from '../types'
import { check, ApiError } from '../v2/api'

export type Phase = 'BASELINE' | 'INCORRECT' | 'CORRECTED'
export type RuleVersion = {
  rule_version_id: string
  rule_key: string
  revision: number
  title: string
  income_limit: number
  award: number
}
export type Item = {
  case_id: string
  run_id: string
  retry_of_run_id: string | null
  run_status: 'RUNNING' | 'SUCCESS' | 'FAILED' | 'CANCELLED'
  execution_state: string
  error_summary: string | null
  income: number
  expected_award: number
  actual_award: number | null
  rule_version_id: string | null
  span_id: string | null
  passed: boolean | null
}
export type Batch = {
  batch_id: string
  phase: Phase
  focus_rule_id: string
  source_batch_id: string | null
  counts: { total: number; pending: number; passed: number; failed: number; ungraded: number }
  items: Item[]
}

type Workbench = { versions: RuleVersion[]; batches: Batch[] }
type Affected = { batch_id: string; rule_version_id: string; items: Pick<Item, 'case_id' | 'run_id' | 'rule_version_id' | 'actual_award'>[] }

const v1 = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000/api/v1'
const configured = import.meta.env.VITE_V3_API_BASE_URL || (import.meta.env.VITE_V2_API_BASE_URL || v1).replace(/\/api\/v[12]\/?$/, '/api/v3')
const base = configured.replace(/\/$/, '') + '/impact'

async function request<T>(path: string, signal: AbortSignal, options?: RequestInit) {
  const timeout = AbortSignal.timeout(15000)
  try {
    const response = await fetch(base + path, { ...options, signal: AbortSignal.any([signal, timeout]) })
    await check(response)
    return (await response.json() as Envelope<T>).data
  } catch (error) {
    if (timeout.aborted && !signal.aborted) throw new Error('请求超时，请刷新状态后重试。')
    if (error instanceof TypeError && !signal.aborted) throw new Error('无法连接后端，请确认 API 已启动。')
    if (error instanceof ApiError && error.status === 404 && !path) throw new Error('当前后端未提供 v3 工作台。请启动集成版。')
    throw error
  }
}

export const impactApi = {
  state: (signal: AbortSignal) => request<Workbench>('', signal),
  setup: (signal: AbortSignal) => request<Partial<Record<Phase, string>>>('/setup', signal, { method: 'POST' }),
  affected: (id: string, signal: AbortSignal) => request<Affected>(`/batches/${encodeURIComponent(id)}/affected`, signal),
  rerun: (id: string, caseIds: string[], key: string, signal: AbortSignal) =>
    request<{ batch_id: string; case_ids: string[] }>(`/batches/${encodeURIComponent(id)}/rerun`, signal, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
      body: JSON.stringify({ case_ids: caseIds }),
    }),
}
