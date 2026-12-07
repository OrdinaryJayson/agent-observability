<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import LoadState from '../components/LoadState.vue'
import TimeFilter from '../components/TimeFilter.vue'
import { useRequest } from '../composables/requests'
import type { TimeWindow } from '../types'
import { count, ms, percent, time } from '../utils/format'
import { v2 } from './api'
import { captureFilters, runSourceLabel } from './capture'
import JsonDetails from './JsonDetails.vue'
import { link, traceLink } from './state'
import type { CaptureScope, ClockMode, JsonObject, OverviewV2, RunView } from './types'

const props = defineProps<{ scope?: CaptureScope }>()
const request = useRequest<OverviewV2>()
const stats = request.data
const series = useRequest<JsonObject[]>()
const recent = useRequest<RunView[]>()
const mode = ref<ClockMode>('REALTIME')
const range = ref<TimeWindow>({})
const metric = ref<'RUNS' | 'TOKENS'>('RUNS')
const showPointValues = ref(false)
const receipt = computed(() => props.scope?.receipt)
const measuredPreview = computed(() => !!props.scope && !props.scope.kind)
const recentRuns = computed(() => measuredPreview.value ? recent.data.value ?? [] : stats.value?.recent_runs ?? [])
const archiveEnd = computed(() => receipt.value && new Date(Date.parse(receipt.value.captured_until) + 1).toISOString())
const seriesBounds = computed(() => {
  const end = range.value.to ?? archiveEnd.value ?? new Date().toISOString()
  const start = range.value.from ?? receipt.value?.captured_from ?? new Date(Date.parse(end) - 7 * 86400000).toISOString()
  return { start, end, spanMs: Date.parse(end) - Date.parse(start) }
})
const minute = computed(() => Boolean(receipt.value) && seriesBounds.value.spanMs <= 2 * 3600000)
const bucketName = computed(() => minute.value ? '分钟' : '日')
const runListFilters = computed(() => ({
  mode: mode.value,
  source: !props.scope ? 'all' : props.scope.kind === 'MEASURED' ? 'measured' : props.scope.kind === 'RESAMPLED' ? 'resampled' : undefined,
  ...range.value,
}))
const runListHref = computed(() => link('run-center', runListFilters.value))
const failedRunsHref = computed(() => link('run-center', { ...runListFilters.value, status: 'FAILED' }))
function bucketLabel(value: unknown) {
  const text = String(value)
  return minute.value ? new Date(text).toISOString().slice(11, 16) : text.slice(5)
}
const columns = computed(() => metric.value === 'RUNS'
  ? [{ key: 'total_runs', label: '总运行', series: 'total' }, { key: 'success_runs', label: '成功', series: 'success' }, { key: 'failed_runs', label: '失败', series: 'failed' }]
  : [{ key: 'input_tokens', label: '输入 Token', series: 'total' }, { key: 'output_tokens', label: '输出 Token', series: 'success' }])
const maximum = computed(() => {
  const max = Math.max(0, ...(series.data.value ?? []).flatMap(point => columns.value.map(column => Number(point[column.key] ?? 0))))
  if (max <= 3) return 3
  const magnitude = 10 ** Math.floor(Math.log10(max / 3))
  return Math.ceil(max / (magnitude * 3)) * magnitude * 3
})
const primaryMetrics = computed(() => stats.value ? [
  ['运行总数', count(stats.value.total_runs), receipt.value ? '按采集时间汇总' : `${count(stats.value.queued_runs)} 排队 · ${count(Math.max(0, stats.value.running_runs - stats.value.queued_runs))} 运行中`],
  ['成功率', percent(stats.value.success_rate), `${count(stats.value.success_runs)} 成功 · ${count(stats.value.failed_runs)} 失败 · ${count(stats.value.cancelled_runs)} 取消`],
  ['P95 执行耗时', ms(stats.value.p95_execution_duration_ms), `P50 ${ms(stats.value.p50_execution_duration_ms)}`],
  ['Span 数量', count(stats.value.total_spans), `${count(stats.value.input_tokens + stats.value.output_tokens)} ${receipt.value && props.scope?.kind !== 'MEASURED' ? '归档 Token' : 'Token'}`],
] : [])
const distribution = computed(() => {
  const value = stats.value
  if (!value) return []
  return [
    { label: '成功', kind: 'success', value: value.success_runs },
    { label: '失败', kind: 'failed', value: value.failed_runs },
    { label: '已取消', kind: 'cancelled', value: value.cancelled_runs },
    { label: '运行中', kind: 'running', value: Math.max(0, value.running_runs - value.queued_runs) },
    { label: '排队', kind: 'queued', value: value.queued_runs },
  ]
})

const runStatus = (run: RunView) => ({ SUCCESS: '成功', FAILED: '失败', CANCELLED: '已取消', RUNNING: run.execution_state === 'QUEUED' ? '排队' : '运行中' })[run.status]

function loadSeries() {
  const { start, end, spanMs } = seriesBounds.value
  if (spanMs <= 0 && receipt.value) {
    series.cancel()
    series.error.value = ''
    series.data.value = []
    return
  }
  if (spanMs > 366 * 86400000) {
    series.cancel()
    series.data.value = null
    series.error.value = '趋势区间最多 366 天，请缩小时间窗口。'
    return
  }
  void series.load(signal => v2.series({ ...captureFilters(props.scope), from: start, to: end, metric: metric.value, granularity: minute.value ? 'MINUTE' : 'DAY', mode: mode.value }, signal))
}
function loadRecent() {
  if (!props.scope || !measuredPreview.value) return
  const filters = { ...range.value, ...captureFilters({ ...props.scope, kind: 'MEASURED' }) }
  void recent.load(async signal => (await v2.runs(filters, undefined, signal)).data)
}
function load() {
  loadRecent()
  void request.load(signal => v2.overview({ ...captureFilters(props.scope), ...range.value, mode: mode.value }, signal))
  loadSeries()
}
function apply(value: TimeWindow) { range.value = value; load() }
function selectMetric(value: 'RUNS' | 'TOKENS') { metric.value = value; loadSeries() }
onMounted(load)
</script>

<template>
  <div class="ops-overview">
    <header class="ops-heading">
      <div><h1>运行总览</h1><p class="ops-intro">查看运行状态、执行耗时与近期轨迹。</p></div>
      <div class="ops-actions">
        <details class="ops-filter">
          <summary>统计范围</summary>
          <div class="ops-filter-panel">
            <label v-if="!scope">时钟模式 <select v-model="mode" name="clock-mode" @change="load"><option value="REALTIME">实时</option><option value="VIRTUAL">虚拟</option></select></label>
            <TimeFilter @apply="apply" />
          </div>
        </details>
        <a class="ops-link" href="#/regression">回归诊断 <span aria-hidden="true">↗</span></a>
      </div>
    </header>
    <div class="ops-snapshot">
      <span v-if="receipt">采集时间 · {{ time(range.from ?? receipt.captured_from) }} 至 {{ time(range.to ?? receipt.captured_until) }}</span>
      <span v-else>{{ mode === 'REALTIME' ? '实时执行' : '虚拟执行' }} · {{ range.from || range.to ? `${range.from ? time(range.from) : '不限'} 至 ${range.to ? time(range.to) : '现在'}` : '全量概览' }}</span>
      <span v-if="stats" class="ops-watermark" :class="{ 'is-stale': stats.aggregate_status.stale }"><i aria-hidden="true"></i>{{ stats.aggregate_status.stale ? '聚合待更新' : '聚合已同步' }} · 水位 {{ stats.aggregate_status.watermark_max_seq }}</span>
    </div>
    <LoadState :loading="request.loading.value" :error="request.error.value" @retry="load">
      <template v-if="stats">
        <div class="ops-metrics">
          <div v-for="[label, value, detail] in primaryMetrics" :key="label"><span>{{ label }}</span><strong>{{ value }}</strong><small>{{ detail }}</small></div>
        </div>
        <div class="ops-lower">
          <section class="ops-section ops-trend">
            <div class="ops-section-heading">
              <div><h2>运行趋势</h2><p>按 UTC {{ bucketName }} · {{ range.from || range.to ? '所选区间' : receipt ? '采集窗口' : '最近七天' }}</p></div>
              <div class="ops-segment" aria-label="趋势指标"><button type="button" :aria-pressed="metric === 'RUNS'" @click="selectMetric('RUNS')">运行</button><button type="button" :aria-pressed="metric === 'TOKENS'" @click="selectMetric('TOKENS')">Token</button></div>
            </div>
            <LoadState :loading="series.loading.value" :error="series.error.value" :empty="!series.data.value?.length" @retry="loadSeries">
              <div class="chart-legend"><span v-for="column in columns" :key="column.key" :class="['legend', column.series]">{{ column.label }}</span></div>
              <div class="ops-chart-layout">
                <div class="ops-y-axis" aria-hidden="true"><span v-for="n in [3,2,1,0]" :key="n">{{ count(maximum * n / 3) }}</span></div>
                <div class="chart-scroll" tabindex="0" :aria-label="'按 UTC ' + bucketName + '分组的趋势图，可滚动'"><ol class="trend-chart" aria-label="运行趋势数据">
                <li v-for="(point, index) in series.data.value" :key="index">
                  <div class="chart-bars">
                    <span v-for="column in columns" :key="column.key" :class="column.series" aria-hidden="true"
                      :title="column.label + ' ' + String(point[column.key] ?? '—')"
                      :style="{ height: (Number(point[column.key] ?? 0) / maximum * 100) + '%' }"></span>
                  </div>
                  <small>{{ bucketLabel(point.date) }}</small>
                </li>
                </ol></div>
              </div>
              <details class="ops-point-details" :open="showPointValues" @toggle="showPointValues = ($event.currentTarget as HTMLDetailsElement).open"><summary>查看趋势读数</summary>
                <div class="table-wrap v2-scroll" tabindex="0" aria-label="趋势读数，可滚动"><table><thead><tr><th scope="col">时间（UTC）</th><th v-for="column in columns" :key="column.key" scope="col">{{ column.label }}</th></tr></thead>
                  <tbody><tr v-for="point in series.data.value" :key="String(point.date)"><th scope="row">{{ point.date }}</th><td v-for="column in columns" :key="column.key">{{ typeof point[column.key] === 'number' ? count(Number(point[column.key])) : '—' }}</td></tr></tbody>
                </table></div>
              </details>
              <JsonDetails label="趋势数据" :value="series.data.value" />
            </LoadState>
          </section>
          <section class="ops-section" aria-labelledby="ops-distribution">
            <div class="ops-section-heading">
              <div><h2 id="ops-distribution">状态分布</h2><p>与核心指标使用同一统计范围</p></div>
              <a v-if="stats.failed_runs" :href="failedRunsHref">查看失败运行 <span aria-hidden="true">↗</span></a>
            </div>
            <div v-if="stats.total_runs" class="ops-status-bar" aria-hidden="true"><i v-for="item in distribution.filter(row => row.value > 0)" :key="item.kind" :class="item.kind" :style="{ flexGrow: item.value }"></i></div>
            <p v-else class="empty">当前范围没有运行，可调整统计范围。</p>
            <ul class="ops-distribution"><li v-for="item in distribution" :key="item.kind"><span :class="['legend', item.kind]">{{ item.label }}</span><strong>{{ count(item.value) }}</strong></li></ul>
          </section>
          <section class="ops-section ops-recent-section">
            <div class="ops-section-heading"><div><h2>{{ measuredPreview ? '近期实测' : '近期运行' }}</h2><p>查看执行状态与耗时</p></div><a :href="runListHref">全部运行 <span aria-hidden="true">↗</span></a></div>
            <LoadState :loading="recent.loading.value" :error="recent.error.value" :empty="!recentRuns.length" empty-text="暂无近期运行。" @retry="loadRecent">
            <div class="table-wrap" tabindex="0" aria-label="近期运行表，可滚动"><table class="ops-recent">
              <thead><tr><th scope="col">工作流 / Run</th><th scope="col">状态</th><th scope="col">排队</th><th scope="col">执行</th></tr></thead>
              <tbody><tr v-for="run in recentRuns.slice(0, 6)" :key="run.run_id">
                <th scope="row"><a :href="traceLink(run.run_id)">{{ run.workflow_name ?? '工作流运行' }}</a><small>{{ run.capture ? `${run.capture.input_key} · v${run.version_no} · ${runSourceLabel(run.source_type, run.capture.kind)}` : run.run_id.slice(0, 8) }}</small></th>
                <td><span :class="['ops-run-status', run.status]">{{ runStatus(run) }}</span></td><td>{{ ms(run.queue_duration_ms) }}</td><td>{{ ms(run.execution_duration_ms) }}</td>
              </tr></tbody>
            </table></div>
            </LoadState>
          </section>
        </div>
        <div class="ops-detail"><span>聚合快照 {{ time(stats.aggregate_status.snapshot_at) }}</span><JsonDetails label="数据集规模" :value="stats.dataset_counts" /></div>
      </template>
    </LoadState>
  </div>
</template>
