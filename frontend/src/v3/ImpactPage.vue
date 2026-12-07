<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { impactApi, type Batch, type Item, type RuleVersion } from './impactApi'
import './impact.css'

const lifetime = new AbortController()
const versions = ref<RuleVersion[]>([])
const batches = ref<Batch[]>([])
const loading = ref(true)
const busy = ref(false)
const error = ref('')
const impact = ref<Awaited<ReturnType<typeof impactApi.affected>> | null>(null)
const rerunKey = ref('')
let timer: ReturnType<typeof setTimeout> | undefined
let fetchVersion = 0

const base = computed(() => batches.value.find(row => row.phase === 'BASELINE'))
const wrong = computed(() => batches.value.find(row => row.phase === 'INCORRECT'))
const repaired = computed(() => batches.value.find(row => row.phase === 'CORRECTED'))
const stillRunning = computed(() => batches.value.some(row => row.counts.pending > 0))
const canSearch = computed(() => !!wrong.value && wrong.value.counts.pending === 0)
const flagged = computed(() => new Set(impact.value?.items.map(item => item.case_id)))
const rulesById = computed(() => new Map(versions.value.map(rule => [rule.rule_version_id, rule])))
const report = computed(() => {
  const lookup = (batch?: Batch) => new Map(batch?.items.map(item => [item.case_id, item]))
  const incorrect = lookup(wrong.value)
  const corrected = lookup(repaired.value)
  return base.value?.items.map(item => ({
    id: item.case_id,
    baseline: item,
    candidate: incorrect.get(item.case_id),
    repaired: corrected.get(item.case_id),
  })) ?? []
})

async function refresh() {
  const token = ++fetchVersion
  clearTimeout(timer)
  try {
    const data = await impactApi.state(lifetime.signal)
    if (token !== fetchVersion || lifetime.signal.aborted) return
    versions.value = data.versions
    batches.value = data.batches
    error.value = ''
    if (stillRunning.value) timer = setTimeout(() => void refresh(), 1000)
  } catch (cause) {
    if (token === fetchVersion && !lifetime.signal.aborted) error.value = String(cause instanceof Error ? cause.message : cause)
  } finally {
    if (token === fetchVersion) loading.value = false
  }
}

async function action(work: () => Promise<unknown>, reload = true) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await work()
    if (reload) await refresh()
  } catch (cause) {
    if (!lifetime.signal.aborted) error.value = String(cause instanceof Error ? cause.message : cause)
  } finally {
    busy.value = false
  }
}

function search() {
  const batch = wrong.value
  if (!batch) return
  void action(async () => {
    impact.value = await impactApi.affected(batch.batch_id, lifetime.signal)
    rerunKey.value = crypto.randomUUID()
  }, false)
}

function rerun() {
  const matched = impact.value
  if (!matched?.items.length) return
  void action(() => impactApi.rerun(matched.batch_id, matched.items.map(item => item.case_id), rerunKey.value, lifetime.signal))
}

const amount = (value: number | null | undefined) => value == null ? '—' : '¥' + value.toLocaleString('zh-CN')
const execution = (item: Item) => ({ RUNNING: item.execution_state === 'QUEUED' ? '排队' : '处理中', SUCCESS: '执行成功', FAILED: '执行失败', CANCELLED: '已取消' }[item.run_status])
function trace(item: Item) {
  const query = new URLSearchParams({ run: item.run_id })
  if (item.span_id) query.set('span', item.span_id)
  return '#/analysis?' + query
}

onMounted(refresh)
onBeforeUnmount(() => { clearTimeout(timer); lifetime.abort() })
</script>

<template>
  <div class="impact-page">
    <header class="impact-title">
      <span class="impact-kicker">数据库课程项目 · V3</span>
      <h1>版本变更与影响</h1>
      <p>一条资助规则被录错后，追踪受到影响的结果，并只重跑这些用例。</p>
    </header>

    <p v-if="error" class="notice error" role="alert">{{ error }} <button class="secondary" @click="refresh">刷新状态</button></p>
    <p v-if="loading && !base" role="status" class="card">正在读取版本影响记录…</p>

    <section v-else-if="!base" class="card impact-start">
      <h2>准备奖学金场景</h2>
      <p>写入固定的 12 条合成用例和三个不可变规则版本，再交给 Worker 执行基线与误录两个批次。重复准备会复用记录。</p>
      <button :disabled="busy" @click="action(() => impactApi.setup(lifetime.signal))">{{ busy ? '正在准备…' : '初始化对照用例' }}</button>
    </section>

    <template v-else>
      <section class="impact-versions" aria-label="资助规则版本">
        <article v-for="rule in versions.filter(entry => entry.rule_key === 'grant-a')" :key="rule.rule_version_id" :class="['impact-version', { 'impact-version-wrong': rule.revision === 2 }]">
          <span class="impact-kicker">资料版本 {{ rule.revision }}</span>
          <h2>{{ rule.title }}</h2>
          <p>月收入上限 <strong>{{ amount(rule.income_limit) }}</strong></p>
          <span class="impact-muted">符合条件可获 {{ amount(rule.award) }}</span>
        </article>
      </section>

      <section class="card impact-investigation">
        <div class="section-heading">
          <div>
            <h2>影响查询与定向重跑</h2>
            <p>查询误录批次实际读取版本 2 的运行。其他规则的用例不会进入重跑清单。</p>
          </div>
          <button :disabled="busy || !canSearch" @click="search">查询影响范围</button>
        </div>
        <p v-if="stillRunning" role="status" class="impact-status">Worker 正在处理 {{ batches.reduce((sum, row) => sum + row.counts.pending, 0) }} 条运行，页面会自动更新。</p>
        <div v-if="impact" class="impact-result" aria-live="polite">
          <template v-if="impact.items.length">
            <div>
              <strong class="impact-count">{{ impact.items.length }} / {{ wrong?.counts.total }}</strong>
              <span class="impact-muted"> 条用例读取了误录版本</span>
              <p class="impact-ids">{{ impact.items.map(item => item.case_id).join('、') }}</p>
            </div>
            <button :disabled="busy || !!repaired || wrong?.counts.ungraded !== 0" @click="rerun">{{ repaired ? '修正批次已生成' : '用版本 3 重跑清单' }}</button>
          </template>
          <p v-else>没有已完成的运行引用这个资料版本。</p>
        </div>
        <p v-if="repaired" class="impact-status">修正批次仅包含 {{ repaired.counts.total }} 条用例。旧结果与原版本仍可查看。</p>
      </section>

      <section class="card" aria-label="用例批次对照">
        <div class="section-heading">
          <div><h2>同一用例的结果对照</h2><p>金额来自核算节点，质量按独立期望值判定。</p></div>
          <span class="impact-muted">{{ report.length }} 条固定用例</span>
        </div>
        <div class="impact-totals" aria-label="批次统计">
          <span>{{ base.counts.passed }}/{{ base.counts.total }} 基线通过</span>
          <span v-if="wrong">{{ wrong.counts.failed }}/{{ wrong.counts.total }} 误录未通过</span>
          <span v-if="repaired">{{ repaired.counts.passed }}/{{ repaired.counts.total }} 定向重跑通过</span>
        </div>
        <div class="table-wrap impact-table">
          <table>
            <thead><tr><th scope="col">用例</th><th scope="col">期望金额</th><th scope="col">基线</th><th scope="col">误录后</th><th scope="col">修正后</th></tr></thead>
            <tbody>
              <tr v-for="row in report" :key="row.id" :data-case="row.id" :class="{ 'impact-flagged': flagged.has(row.id) }">
                <th scope="row">{{ row.id }}<small>月收入 {{ amount(row.baseline.income) }}</small></th>
                <td>{{ amount(row.baseline.expected_award) }}</td>
                <td v-for="[stage, item] in ([['基线', row.baseline], ['误录', row.candidate], ['修正', row.repaired]] as const)" :key="stage">
                  <template v-if="item">
                    <div class="impact-cell"><strong>{{ amount(item.actual_award) }}</strong>
                      <span v-if="item.passed !== null" :class="item.passed ? 'impact-pass' : 'impact-fail'">{{ item.passed ? '通过' : '不符' }}</span>
                    </div>
                    <small>{{ execution(item) }}<span v-if="item.rule_version_id"> · {{ rulesById.get(item.rule_version_id)?.title }}</span></small>
                    <small v-if="item.error_summary" class="impact-fail">{{ item.error_summary }}</small>
                    <a :href="trace(item)" :aria-label="row.id + ' ' + stage + '运行轨迹'">运行轨迹</a>
                  </template>
                  <span v-else class="impact-muted">{{ repaired ? '未重跑' : '—' }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>
</template>
