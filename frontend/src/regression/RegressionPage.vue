<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRequest } from '../composables/requests'
import { traceLink } from '../v2/state'
import { regressionApi } from './api'
import './regression.css'

const props = defineProps<{ initialBatch?: string; initialView?: string }>()
const library = useRequest<Awaited<ReturnType<typeof regressionApi.library>>>()
const batch = useRequest<Awaited<ReturnType<typeof regressionApi.batch>>>()
const evidence = useRequest<Awaited<ReturnType<typeof regressionApi.evidence>>>()
const experiment = useRequest<Awaited<ReturnType<typeof regressionApi.experiment>>>()
const write = useRequest<{ batch_id: string }>()
const rebuild = useRequest<Awaited<ReturnType<typeof regressionApi.rebuild>>>()
const active = ref(props.initialBatch ?? '')
const selected = ref('')
const tab = ref<'diagnosis' | 'pairs' | 'experiment'>(props.initialView === 'experiment' ? 'experiment' : 'diagnosis')
const creating = ref(false)
const title = ref('')
const versionA = ref('')
const versionB = ref('')
const seeds = ref('24')
const versions = computed(() => library.data.value?.versions ?? [])
const choices = computed(() => versions.value.filter(v => v.workflow_id === versions.value.find(a => a.version_id === versionA.value)?.workflow_id && v.version_id !== versionA.value))
const report = shallowRef<Awaited<ReturnType<typeof regressionApi.batch>> | null>(null)
const batchOptions = computed(() => {
  const batches = library.data.value?.batches ?? []
  const current = report.value?.batch
  return current && !batches.some(item => item.batch_id === current.batch_id) ? [current, ...batches] : batches
})
const metrics = computed(() => report.value?.metrics)
const finished = computed(() => !!report.value && report.value.metrics.complete === report.value.pairs.length)
const rankedNodes = computed(() => [...(report.value?.nodes ?? [])].sort((a, b) => {
  const latencyChange = (b.candidate_p95_ms - b.baseline_p95_ms) - (a.candidate_p95_ms - a.baseline_p95_ms)
  const waitChange = b.observed_wait_pairs - a.observed_wait_pairs
  const retryChange = (b.candidate_retries - b.baseline_retries) - (a.candidate_retries - a.baseline_retries)
  if (report.value?.batch.capture) return latencyChange || waitChange || retryChange
  return waitChange || retryChange || latencyChange
}))
const currentNode = computed(() => report.value?.nodes.find(n => n.node_key === selected.value))
const firstEvidence = computed(() => evidence.data.value?.[0])
const delay = computed(() => {
  const m = metrics.value
  return m?.candidate_p95_ms != null && m.baseline_p95_ms != null ? m.candidate_p95_ms - m.baseline_p95_ms : null
})
const sorted = computed(() => [...(report.value?.pairs ?? [])].sort((a, b) => (b.candidate_ms ?? 0) - (a.candidate_ms ?? 0) || a.input_key.localeCompare(b.input_key)))
const chartPairs = computed(() => sorted.value.filter(p => p.baseline_status === 'SUCCESS' && p.candidate_status === 'SUCCESS' && p.baseline_ms != null && p.candidate_ms != null))
const chartLimit = computed(() => {
  const ends = chartPairs.value.map(p => Math.max(p.baseline_ms ?? 0, p.candidate_ms ?? 0)).sort((a, b) => a - b)
  const peak = ends.at(-1) ?? 0
  const nearTail = ends[Math.floor((ends.length - 1) * 0.95)] ?? peak
  return Math.max(100, Math.ceil((ends.length >= 20 && peak > nearTail * 1.5 ? nearTail : peak) / 100) * 100)
})
const offScale = computed(() => chartPairs.value.filter(p => Math.max(p.baseline_ms ?? 0, p.candidate_ms ?? 0) > chartLimit.value))
const plotPosition = (latency: number | null) => `${Math.min(100, 100 * (latency ?? 0) / chartLimit.value)}%`
let timer: number | undefined
let demoKey: string | undefined
let previousSubmission: { key: string; json: string } | undefined
const starterKey = 'regression-starter-demo-v1'

const ms = (value: number | null | undefined) => value == null ? '—' : value.toFixed(1)
const delta = (value: number | null) => value == null ? '—' : `${value > 0 ? '+' : ''}${ms(value)}`
const traceStatus = (status: string) => ({ SUCCESS: '成功', FAILED: '失败', CANCELLED: '取消', RUNNING: '进行中' }[status] ?? status)

async function loadBatch() {
  window.clearTimeout(timer)
  const id = active.value
  if (!id) return
  const result = await batch.load(signal => regressionApi.batch(id, signal))
  if (active.value !== id || !result) return
  report.value = result
  const nodes = rankedNodes.value
  if (!selected.value && nodes.length) selected.value = nodes[0].node_key
  if (!finished.value) timer = window.setTimeout(loadBatch, 1400)
}

function openBatch(id: string) {
  if (id === active.value) return
  location.hash = '/regression?batch=' + encodeURIComponent(id) + (tab.value === 'experiment' ? '&view=experiment' : '')
}

async function reloadLibrary() {
  const items = await library.load(regressionApi.library)
  if (active.value || !items) return
  const preferred = items.latest_capture_batch_id ?? (items.batches.find(item => item.is_complete) ?? items.batches[0])?.batch_id
  if (preferred) openBatch(preferred)
  else if (tab.value !== 'experiment' && !write.loading.value) await runDemo(starterKey)
}

async function runDemo(keyOverride?: string) {
  if (write.loading.value) return
  const key = keyOverride ?? (library.data.value?.batches.length === 0 ? starterKey : (demoKey ??= crypto.randomUUID()))
  await write.load(signal => regressionApi.demo(key, signal))
  if (write.data.value && !write.error.value) {
    demoKey = undefined
    openBatch(write.data.value.batch_id)
  }
}

async function start() {
  const body = { title: title.value.trim(), baseline_version_id: versionA.value, candidate_version_id: versionB.value,
    seeds: Array.from({ length: Number(seeds.value) }, (_, i) => i + 1) }
  const json = JSON.stringify(body)
  const key = previousSubmission?.json === json ? previousSubmission.key : crypto.randomUUID()
  previousSubmission = { key, json }
  await write.load(signal => regressionApi.start(body, key, signal))
  if (write.data.value && !write.error.value) {
    creating.value = false
    previousSubmission = undefined
    openBatch(write.data.value.batch_id)
  }
}

watch(selected, () => {
  rebuild.cancel()
  rebuild.data.value = null
  rebuild.error.value = ''
})
watch([selected, () => metrics.value?.complete], ([node]) => {
  if (node) void evidence.load(signal => regressionApi.evidence(active.value, node, signal))
})
watch(tab, value => { if (value === 'experiment' && !experiment.data.value) void experiment.load(regressionApi.experiment) }, { immediate: true })
onMounted(() => { void reloadLibrary(); void loadBatch() })
onBeforeUnmount(() => window.clearTimeout(timer))
</script>

<template>
  <div class="reg-workspace">
    <header class="reg-heading">
      <div><h1>Agent 回归诊断</h1><p v-if="report">{{ report.batch.workflow }} <span>·</span> 基线 v{{ report.batch.baseline_version }} <span>→</span> 候选 v{{ report.batch.candidate_version }}</p></div>
      <div class="reg-tools">
        <button type="button" class="reg-secondary" :disabled="write.loading.value" @click="creating = !creating">新建对照</button>
        <button type="button" :disabled="write.loading.value || library.loading.value" @click="runDemo()">{{ write.loading.value ? '正在准备对照…' : '运行受控对照' }}</button>
      </div>
    </header>

    <form v-if="creating" class="reg-form" @submit.prevent="start">
      <label>批次名称<input v-model="title" required maxlength="120" placeholder="例如 检索策略变更" /></label>
      <label>基线版本<select v-model="versionA" required @change="versionB = ''"><option value="" disabled>选择版本</option><option v-for="v in versions" :key="v.version_id" :value="v.version_id">{{ v.name }} · v{{ v.version_no }}</option></select></label>
      <label>候选版本<select v-model="versionB" required><option value="" disabled>选择同工作流版本</option><option v-for="v in choices" :key="v.version_id" :value="v.version_id">{{ v.name }} · v{{ v.version_no }}</option></select></label>
      <label>输入数<input v-model="seeds" type="number" min="1" max="64" required /></label>
      <button :disabled="write.loading.value">提交批次</button>
    </form>
    <p v-if="write.error.value || library.error.value || batch.error.value" class="reg-error" role="alert">{{ write.error.value || library.error.value || batch.error.value }} <button v-if="batch.error.value || library.error.value" type="button" class="reg-secondary" @click="batch.error.value ? loadBatch() : reloadLibrary()">刷新</button></p>

    <div class="reg-bar">
      <div class="reg-tabs" aria-label="工作台视图">
        <button v-for="item in ([['diagnosis', '诊断概览'], ['pairs', '配对运行'], ['experiment', '数据库证据']] as const)" :key="item[0]" type="button" :aria-pressed="tab === item[0]" @click="tab = item[0]">{{ item[1] }}</button>
      </div>
      <label v-if="batchOptions.length" class="reg-picker"><span>批次</span><select :value="active" @change="openBatch(($event.target as HTMLSelectElement).value)"><option v-for="b in batchOptions" :key="b.batch_id" :value="b.batch_id">{{ b.title }} · {{ new Date(b.created_at).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) }}</option></select></label>
    </div>

    <template v-if="tab === 'experiment'">
      <section class="reg-section">
        <div class="reg-section-head"><h2>Span 明细与节点指标表</h2><a v-if="experiment.data.value" :href="regressionApi.experimentDownload" download>原始样本与执行计划 ↗</a></div>
        <p v-if="experiment.loading.value" role="status">正在读取实验记录…</p>
        <p v-else-if="experiment.error.value" class="reg-error">{{ experiment.error.value }}</p>
        <p v-else-if="!experiment.data.value">暂无本机实验记录。</p>
        <template v-else>
          <p class="reg-muted">{{ experiment.data.value.engine }} · 每案 {{ experiment.data.value.warmups }} 次预热、{{ experiment.data.value.repetitions }} 次正式测量 · 基准负载</p>
          <div class="reg-experiment-plot" aria-label="各数据规模的查询 P50 对照">
            <div class="reg-section-head"><h3>查询 P50 <small>· 每档独立刻度</small></h3><div class="reg-legend reg-exp-legend"><span>Span 明细</span><span>节点指标表</span></div></div>
            <div class="reg-experiment-rows">
              <div v-for="row in experiment.data.value.sizes" :key="row.pairs" class="reg-experiment-card">
                <div class="reg-section-head"><strong>{{ row.spans.toLocaleString() }} Span</strong><span v-if="row.raw_p50_ms > 0" :class="row.raw_p50_ms >= row.facts_p50_ms ? 'reg-benefit' : 'reg-accent'">{{ row.raw_p50_ms >= row.facts_p50_ms ? '下降' : '上升' }} {{ (Math.abs(1 - row.facts_p50_ms / row.raw_p50_ms) * 100).toFixed(1) }}%</span></div>
                <div v-for="[label, value] in ([['Span 明细', row.raw_p50_ms], ['节点指标表', row.facts_p50_ms]] as const)" :key="label" class="reg-experiment-lane">
                  <span>{{ label }}</span><span class="db-track" aria-hidden="true"><i :style="{width: `${100 * value / Math.max(0.001, row.raw_p50_ms, row.facts_p50_ms)}%`}"></i></span><b>{{ ms(value) }} ms</b>
                </div>
              </div>
            </div>
          </div>
          <div class="reg-table" tabindex="0" aria-label="三档 PostgreSQL 实测结果，可滚动"><table><thead><tr><th scope="col">输入对 / Span</th><th scope="col">明细 P50 / P95 · ms</th><th scope="col">指标表 P50 / P95 · ms</th><th scope="col">额外写入 P50 · ms / Run</th><th scope="col">指标表及索引</th><th scope="col">结果核对</th></tr></thead><tbody><tr v-for="row in experiment.data.value.sizes" :key="row.pairs"><th scope="row">{{ row.pairs.toLocaleString() }} / {{ row.spans.toLocaleString() }}</th><td>{{ ms(row.raw_p50_ms) }} / {{ ms(row.raw_p95_ms) }}</td><td>{{ ms(row.facts_p50_ms) }} / {{ ms(row.facts_p95_ms) }}</td><td>{{ row.write_p50_ms.toFixed(3) }}</td><td>{{ (row.bytes / 1024).toFixed(0) }} KiB</td><td><span :class="['badge', row.verified ? 'SUCCESS' : 'ERROR']">{{ row.verified ? '一致' : '不一致' }}</span></td></tr></tbody></table></div>
          <p class="reg-muted reg-measurement-note">读取耗时包含客户端取数和哈希。写入耗时不含 WAL 或提交。实验在隔离库内使用固定规模的基准负载。</p>
        </template>
      </section>
    </template>

    <template v-else-if="report && metrics">
      <div class="reg-status" aria-live="polite">
        <span :class="['reg-state', { 'is-warn': report.regressed }]">{{ !finished ? '批次运行中' : report.regressed === null ? '样本不足' : report.regressed ? '尾延迟回归' : '未触发尾延迟阈值' }}</span>
        <span>{{ metrics.complete }} / {{ report.pairs.length }} 对完成</span>
        <span v-if="report.batch.capture">模型实测 · {{ report.batch.capture.model }}</span>
        <span v-else-if="report.batch.is_demo">受控对照</span>
        <progress v-if="!finished" :value="metrics.complete" :max="report.pairs.length" aria-label="已完成配对" />
      </div>
      <p v-if="report.batch.capture" class="reg-muted reg-capture-note">使用 {{ report.pairs.length }} 对实测输入。两版的复核指令与输出上限均有变化，采集记录保留了模型响应的长度告警。</p>
      <div class="reg-metrics">
        <div><span>执行 P95 · ms</span><strong>{{ ms(metrics.baseline_p95_ms) }} <i>→</i> {{ ms(metrics.candidate_p95_ms) }}</strong></div>
        <div><span>执行 P95 变化 · ms</span><strong :class="{ 'reg-accent': report.regressed }">{{ delta(delay) }}</strong></div>
        <div><span>成功数 · 基线 / 候选</span><strong>{{ metrics.baseline_success }} <i>/</i> {{ metrics.candidate_success }}</strong><small>每版 {{ report.pairs.length }} 次</small></div>
        <div><span>排队 P95 · ms</span><strong v-if="report.batch.capture">未采集</strong><strong v-else>{{ ms(metrics.baseline_queue_p95_ms) }} <i>→</i> {{ ms(metrics.candidate_queue_p95_ms) }}</strong></div>
      </div>

      <section v-if="tab === 'pairs'" class="reg-section">
        <h2>配对运行</h2>
        <div class="reg-table"><table><thead><tr><th>{{ report.batch.capture ? '输入编号' : '输入 / 种子' }}</th><th>基线执行 · ms</th><th>候选执行 · ms</th><th>变化 · ms</th></tr></thead><tbody>
          <tr v-for="p in sorted" :key="p.input_key"><th>{{ p.input_key }} <small v-if="!report.batch.capture">{{ p.seed }}</small></th><td><a :href="traceLink(p.baseline_run_id)">{{ traceStatus(p.baseline_status) }} · {{ ms(p.baseline_ms) }} ↗</a></td><td><a :href="traceLink(p.candidate_run_id)">{{ traceStatus(p.candidate_status) }} · {{ ms(p.candidate_ms) }} ↗</a></td><td>{{ delta(p.candidate_ms != null && p.baseline_ms != null ? p.candidate_ms - p.baseline_ms : null) }}</td></tr>
        </tbody></table></div>
      </section>

      <template v-else>
        <div class="reg-analysis-grid">
          <section class="reg-section">
            <div class="reg-section-head"><h2>节点耗时差异</h2><span class="reg-muted">P95 · ms</span></div>
            <div v-if="report.nodes.length" class="reg-nodes">
              <button v-for="n in rankedNodes" :key="n.node_key" :aria-pressed="n.node_key === selected" type="button" @click="selected = n.node_key">
                <span><code>{{ n.node_key }}</code><small>{{ n.samples }} 对 · {{ n.baseline_retries }} → {{ n.candidate_retries }} 次运行重试</small></span>
                <span class="reg-node-value"><strong>{{ delta(n.candidate_p95_ms - n.baseline_p95_ms) }}</strong><small :class="{ 'reg-accent': n.observed_wait_pairs }">{{ n.observed_wait_pairs ? `${n.observed_wait_pairs} 对合并等候增加` : '未观察到合并等候增加' }}</small></span>
              </button>
            </div>
            <p v-else class="reg-muted">{{ finished ? '没有可用于对照的成功节点。' : '批次结束后生成节点诊断。' }}</p>
            <p v-if="report.unaligned_nodes.length" class="reg-muted">无法对齐 {{ report.unaligned_nodes.join('、') }}</p>
          </section>
          <section class="reg-section">
            <div class="reg-section-head"><h2>执行耗时分布</h2><div class="reg-legend"><span>基线</span><span>候选</span></div></div>
            <div v-if="chartPairs.length" class="reg-plot" role="img" aria-label="按候选执行耗时排序的双成功配对分布">
              <div v-for="p in chartPairs" :key="p.input_key" class="reg-plot-row" :title="`${p.input_key} · ${ms(p.baseline_ms)} → ${ms(p.candidate_ms)} ms`" :style="{ '--a': plotPosition(p.baseline_ms), '--b': plotPosition(p.candidate_ms) }"><i></i><b></b><em></em></div>
            </div>
            <div v-if="chartPairs.length" class="reg-axis"><span>0</span><span>{{ chartLimit / 2 }}</span><span>{{ chartLimit }} ms</span></div>
            <p v-else class="reg-muted">暂无双成功配对。</p>
            <p v-if="offScale.length" class="reg-muted reg-overflow">{{ offScale.length }} 对超出图轴范围，已标在边界。最大耗时 {{ ms(Math.max(...offScale.flatMap(p => [p.baseline_ms ?? 0, p.candidate_ms ?? 0]))) }} ms。</p>
          </section>
        </div>

        <section v-if="currentNode" class="reg-section reg-evidence">
          <div class="reg-section-head"><h2>轨迹证据 <code>{{ currentNode.node_key }}</code></h2><span class="reg-muted">{{ ms(currentNode.baseline_p95_ms) }} → {{ ms(currentNode.candidate_p95_ms) }} ms</span></div>
          <p v-if="evidence.loading.value" role="status">读取轨迹证据…</p>
          <p v-else-if="evidence.error.value" class="reg-error">{{ evidence.error.value }}</p>
          <template v-else-if="firstEvidence">
            <div class="reg-table"><table><thead><tr><th scope="col">输入</th><th scope="col">基线轨迹</th><th scope="col">候选轨迹</th><th scope="col">合并证据</th></tr></thead><tbody>
              <tr v-for="e in evidence.data.value" :key="e.input_key"><th scope="row">{{ e.input_key }}</th><td><a :href="traceLink(e.baseline_run_id, e.baseline_span_id)">{{ ms(e.baseline_ms) }} ms ↗</a></td><td><a :href="traceLink(e.candidate_run_id, e.candidate_span_id, e.candidate_event_id ?? undefined)">{{ ms(e.candidate_ms) }} ms ↗</a><small>{{ e.attempts }} 次尝试 · 退避 {{ e.backoff_ms }} ms</small></td><td><strong v-if="e.observed_wait" class="reg-accent">等待增加</strong><span>{{ e.join_target ? `${e.join_target} · 比其他分支晚 ${ms(e.join_margin_ms)} ms` : '无合并等待记录' }}</span></td></tr>
            </tbody></table></div>
            <div class="reg-rebuild"><button class="reg-secondary" :disabled="rebuild.loading.value" @click="rebuild.load(signal => regressionApi.rebuild(firstEvidence!.candidate_run_id, signal))">从 Journal 重建 {{ firstEvidence.input_key }}</button><span v-if="rebuild.data.value" role="status">序号 {{ rebuild.data.value.journal_seq }} · {{ rebuild.data.value.node_count }} 个节点 · {{ rebuild.data.value.matched ? '与原指标一致' : '已修复指标' }}</span><span v-if="rebuild.error.value" class="reg-error" role="alert">{{ rebuild.error.value }}</span></div>
          </template>
          <p v-else class="reg-muted">没有可用轨迹证据。</p>
        </section>
      </template>
    </template>
    <div v-else class="reg-empty" role="status"><h2>{{ write.loading.value ? '正在准备受控对照' : batch.loading.value || library.loading.value ? '正在加载批次' : '暂无对照批次' }}</h2></div>
  </div>
</template>
