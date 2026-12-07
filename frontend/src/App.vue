<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import LoadState from './components/LoadState.vue'
import { useRequest } from './composables/requests'
import AgentsPage from './pages/AgentsPage.vue'
import TasksPage from './pages/TasksPage.vue'
import { count, timeZone } from './utils/format'
import { v2 } from './v2/api'
import { link } from './v2/state'
import type { CaptureScope, ModelCapture } from './v2/types'
import ComparePage from './v2/ComparePage.vue'
import DataPage from './v2/DataPage.vue'
import ExperimentsPage from './v2/ExperimentsPage.vue'
import OverviewV2Page from './v2/OverviewV2Page.vue'
import RunsV2Page from './v2/RunsV2Page.vue'
import SearchPage from './v2/SearchPage.vue'
import TraceV2Page from './v2/TraceV2Page.vue'
import WorkflowsPage from './v2/WorkflowsPage.vue'
import ImpactPage from './v3/ImpactPage.vue'
import RegressionPage from './regression/RegressionPage.vue'

const primary = [['/', '运行总览'], ['/workflows', '工作流'], ['/run-center', '运行中心'], ['/regression', '回归诊断']]
const menus = [
  { label: '轨迹工具', links: [['/analysis', '轨迹分析'], ['/search', '日志检索'], ['/compare', '运行对比']] },
  { label: '数据与资源', links: [['/experiments', '数据库实验'], ['/data', '数据与设计'], ['/resources', '任务与 Agent'], ['/impact', '版本变更与影响']] },
]
const hash = ref(location.hash)
const path = computed(() => hash.value.slice(1).split('?')[0] || '/')
const params = computed(() => new URLSearchParams(hash.value.split('?')[1] || ''))
type Source = 'capture' | 'measured' | 'resampled' | 'all'
const capturePages = ['/', '/run-center', '/search', '/compare']
const linkedFilters = ['task_id', 'agent_id', 'version_id', 'version', 'run_id', 'trace_id']
const scopedPage = computed(() => capturePages.includes(path.value))
const source = computed<Source>(() => {
  const choice = params.value.get('source')
  if (choice === 'capture' || choice === 'measured' || choice === 'resampled' || choice === 'all') return choice
  return linkedFilters.some(key => params.value.get(key)) ? 'all' : 'capture'
})
const captureRequest = useRequest<ModelCapture | null>()
const captureReady = ref(false)
const capture = captureRequest.data
const scope = computed<CaptureScope | undefined>(() => {
  if (!capture.value || source.value === 'all') return undefined
  const kind = source.value === 'measured' ? 'MEASURED' : source.value === 'resampled' ? 'RESAMPLED' : undefined
  return { receipt: capture.value, kind }
})
async function loadCapture() {
  if (await captureRequest.load(v2.latestCapture) !== undefined) captureReady.value = true
}
watch(scopedPage, supported => {
  if (supported && !captureReady.value && !captureRequest.loading.value) void loadCapture()
}, { immediate: true })
function sourceLink(choice: string) {
  return link(path.value.slice(1), { ...Object.fromEntries(params.value), source: choice })
}
function selectSource(event: Event) {
  location.hash = sourceLink((event.target as HTMLSelectElement).value)
}
const nav = ref<HTMLElement>()
const workspace = ref<HTMLElement>()
const theme = ref<'dark' | 'light'>('dark')
try { if (localStorage.getItem('observability-theme') === 'light') theme.value = 'light' } catch { /* Storage is optional. */ }
watch(theme, value => {
  document.documentElement.dataset.theme = value
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', value === 'dark' ? '#111923' : '#f2f5f9')
}, { immediate: true })
function toggleTheme() {
  theme.value = theme.value === 'dark' ? 'light' : 'dark'
  try { localStorage.setItem('observability-theme', theme.value) } catch { /* Keep the in-memory choice. */ }
}
const resourceKind = computed(() => params.value.get('kind') === 'agents' ? 'agents' : 'tasks')
const section = computed(() => [...primary, ...menus.flatMap(menu => menu.links)].find(([url]) => url === path.value)?.[1] ?? '页面不存在')

function closeMenus(except?: HTMLDetailsElement) {
  nav.value?.querySelectorAll<HTMLDetailsElement>('details[open]').forEach(menu => {
    if (menu !== except) menu.open = false
  })
}
function navigate() {
  hash.value = location.hash
  closeMenus()
  window.scrollTo(0, 0)
}
function dismiss(event: PointerEvent) {
  if (event.target instanceof Node && !nav.value?.contains(event.target)) closeMenus()
}
function onMenu(event: Event) {
  const target = event.currentTarget as HTMLDetailsElement
  if (target.open) closeMenus(target)
}

window.addEventListener('hashchange', navigate)
window.addEventListener('pointerdown', dismiss)
onBeforeUnmount(() => {
  window.removeEventListener('hashchange', navigate)
  window.removeEventListener('pointerdown', dismiss)
})
</script>

<template>
  <div class="desktop-console" :data-theme="theme">
    <a class="console-skip" href="#workspace" @click.prevent="workspace?.focus()">跳到主要内容</a>
    <header class="console-header">
      <div class="console-header-inner">
        <a class="console-brand" href="#/" aria-label="Agent Observability · 运行总览">
          <span class="console-logo" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6">
              <path d="M7.5 6.5 16.5 12l-9 5.5M6 8v8" />
              <circle cx="6" cy="5" r="2" /><circle cx="18" cy="12" r="2" /><circle cx="6" cy="19" r="2" />
            </svg>
          </span>
          <span>Agent Observability<small>执行观测台</small></span>
        </a>
        <nav ref="nav" class="console-nav" aria-label="主导航" @keydown.esc="closeMenus()">
          <a v-for="[url, title] in primary" :key="url" :href="'#' + url" :aria-current="path === url ? 'page' : undefined">{{ title }}</a>
          <details v-for="menu in menus" :key="menu.label" class="console-menu"
            :class="{ 'is-current': menu.links.some(([url]) => url === path) }" @toggle="onMenu">
            <summary>{{ menu.label }} <span class="console-chevron" aria-hidden="true"></span></summary>
            <div class="console-menu-panel">
              <a v-for="[url, title] in menu.links" :key="url" :href="'#' + url" :aria-current="path === url ? 'page' : undefined" @click="closeMenus()">{{ title }}</a>
            </div>
          </details>
        </nav>
        <div class="console-utilities">
          <span class="console-context" :title="'本地时区 '+timeZone">{{ timeZone }}</span>
          <button class="secondary console-theme" type="button" @click="toggleTheme">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
              <path v-if="theme === 'light'" d="M20 15a8.2 8.2 0 0 1-11-11 8.2 8.2 0 1 0 11 11Z" />
              <template v-else><circle cx="12" cy="12" r="4" /><path d="M12 2v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2" /></template>
            </svg>
            {{ theme === 'dark' ? '浅色' : '深色' }}
          </button>
        </div>
      </div>
    </header>

    <main id="workspace" ref="workspace" tabindex="-1" class="workspace-content">
      <div v-if="path !== '/'" class="console-location"><a href="#/">工作台</a><span aria-hidden="true">/</span>{{ section }}</div>
      <section v-if="scopedPage && capture" class="console-source" aria-label="运行数据范围">
        <label for="console-run-source">数据范围</label>
        <select id="console-run-source" :value="source" @change="selectSource">
          <option value="capture">模型采集批次</option>
          <option value="measured">仅实测</option>
          <option value="resampled">仅重采样</option>
          <option value="all">全部运行</option>
        </select>
        <p v-if="scope"><span>{{ capture.model }}</span><span>{{ count(capture.measured_runs) }} 实测 · {{ count(capture.resampled_runs) }} 重采样</span></p>
      </section>
      <LoadState v-if="scopedPage && source !== 'all' && !captureReady"
        :loading="captureRequest.loading.value" :error="captureRequest.error.value" @retry="loadCapture" />
      <OverviewV2Page v-else-if="path === '/'" :key="hash" :scope="scope" />
      <WorkflowsPage v-else-if="path === '/workflows'" :key="'workflows:' + hash" :workflow-id="params.get('id') ?? undefined" />
      <RunsV2Page v-else-if="path === '/run-center'" :key="'run-center:' + hash" :search="params.toString()" :version-id="params.get('version') ?? undefined" :scope="scope" />
      <ImpactPage v-else-if="path === '/impact'" />
      <RegressionPage v-else-if="path === '/regression'" :key="hash" :initial-batch="params.get('batch') ?? undefined" :initial-view="params.get('view') ?? undefined" />
      <TraceV2Page v-else-if="path === '/analysis'" :key="'analysis:' + hash"
        :run-id="params.get('run') ?? undefined" :span-id="params.get('span') ?? undefined" :event-id="params.get('event') ?? undefined" />
      <SearchPage v-else-if="path === '/search'" :key="'search:' + hash" :search="params.toString()" :scope="scope" />
      <ComparePage v-else-if="path === '/compare'" :key="hash" :scope="scope" />
      <ExperimentsPage v-else-if="path === '/experiments'" :key="'experiments:' + hash" :experiment-id="params.get('id') ?? undefined" />
      <DataPage v-else-if="path === '/data'" :key="'data:' + hash" :dataset-id="params.get('dataset') ?? undefined" />
      <template v-else-if="path === '/resources'">
        <nav class="console-resource-tabs" aria-label="资源类型">
          <a href="#/resources?kind=tasks" :aria-current="resourceKind === 'tasks' ? 'page' : undefined">任务</a>
          <a href="#/resources?kind=agents" :aria-current="resourceKind === 'agents' ? 'page' : undefined">Agent</a>
        </nav>
        <AgentsPage v-if="resourceKind === 'agents'" />
        <TasksPage v-else workflow-only />
      </template>
      <section v-else class="page-heading"><h1>页面不存在</h1><p><a href="#/">返回运行总览</a></p></section>
      <a v-if="scopedPage && source !== 'all' && captureRequest.error.value" :href="sourceLink('all')">查看全部运行</a>
    </main>
  </div>
</template>
