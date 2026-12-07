import { check } from '../v2/api'
import type { Envelope } from '../types'
import type { ModelCapture } from '../v2/types'

export type Batch = {
  batch_id: string; title: string; workflow: string; baseline_version: number; candidate_version: number
  is_demo: boolean; created_at: string; is_complete?: boolean; capture?: ModelCapture
}
type Version = { version_id: string; workflow_id: string; version_no: number; name: string }
export type Pair = {
  input_key: string; seed: number; baseline_run_id: string; candidate_run_id: string
  baseline_status: string; candidate_status: string; baseline_ms: number | null; candidate_ms: number | null
}
export type NodeMetric = {
  node_key: string; samples: number; baseline_p95_ms: number; candidate_p95_ms: number
  baseline_retries: number; candidate_retries: number; baseline_errors: number; candidate_errors: number
  observed_wait_pairs: number
}
export type Evidence = Pick<Pair, 'input_key' | 'baseline_run_id' | 'candidate_run_id'> & {
  baseline_span_id: string; candidate_span_id: string; candidate_event_id: string | null; baseline_ms: number; candidate_ms: number
  attempts: number; backoff_ms: number; join_target: string | null; join_margin_ms: number | null; observed_wait: boolean
}
export type Experiment = {
  engine: string; repetitions: number; warmups: number
  sizes: { pairs: number; spans: number; raw_p50_ms: number; raw_p95_ms: number; facts_p50_ms: number
    facts_p95_ms: number; write_p50_ms: number; bytes: number; verified: boolean }[]
}
type Report = {
  batch: Batch; pairs: Pair[]; regressed: boolean | null; nodes: NodeMetric[]; unaligned_nodes: string[]
  metrics: {
    complete: number; baseline_success: number; candidate_success: number; successful_pairs: number
    baseline_p95_ms: number | null; candidate_p95_ms: number | null
    baseline_queue_p95_ms: number | null; candidate_queue_p95_ms: number | null
  }
}

const v1 = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000/api/v1'
const origin = import.meta.env.VITE_V4_API_BASE_URL || (import.meta.env.VITE_V2_API_BASE_URL || v1).replace(/\/api\/v[12]\/?$/, '/api/v4')
const base = origin.replace(/\/$/, '') + '/regression'

async function request<T>(path: string, signal: AbortSignal, body?: object, key?: string) {
  const response = await fetch(base + path, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(20000)]),
    ...(body ? { method: 'POST', body: JSON.stringify(body), headers: {
      'Content-Type': 'application/json', ...(key ? { 'Idempotency-Key': key } : {}),
    } } : {}),
  })
  await check(response)
  return (await response.json() as Envelope<T>).data
}

export const regressionApi = {
  experimentDownload: base + '/experiment/download',
  library: (signal: AbortSignal) => request<{ batches: Batch[]; versions: Version[]; latest_capture_batch_id?: string }>('', signal),
  demo: (key: string, signal: AbortSignal) => request<{ batch_id: string }>('/demo', signal, {}, key),
  start: (body: { title: string; baseline_version_id: string; candidate_version_id: string; seeds: number[] }, key: string, signal: AbortSignal) =>
    request<{ batch_id: string }>('/batches', signal, body, key),
  batch: (id: string, signal: AbortSignal) => request<Report>('/batches/' + encodeURIComponent(id), signal),
  evidence: (id: string, node: string, signal: AbortSignal) =>
    request<Evidence[]>('/batches/' + encodeURIComponent(id) + '/evidence?' + new URLSearchParams({ node }), signal),
  rebuild: (id: string, signal: AbortSignal) => request<{ journal_seq: number; matched: boolean; node_count: number }>('/runs/' + encodeURIComponent(id) + '/rebuild', signal, {}),
  experiment: (signal: AbortSignal) => request<Experiment | null>('/experiment', signal),
}
