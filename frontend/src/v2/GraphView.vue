<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watchEffect } from 'vue'
import { layoutGraph, nodeHeight, nodeWidth, type GraphEdge, type GraphNode } from './graph'

const props = defineProps<{ nodes: GraphNode[]; edges: GraphEdge[]; selected?: string; highlight?: string[]; highlightLinks?: boolean; movable?: boolean }>()
const emit = defineEmits<{ select: [id: string] }>()
const viewport = ref<HTMLElement>()
const canvas = ref<HTMLCanvasElement>()
const zoom = ref(1)
let autoFit = true
const query = ref('')
const locateNotice = ref('')
const moved = ref<Record<string, { x: number; y: number }>>({})
const moving = ref('')
let drag: { id: number; nodeId: string; x: number; y: number; left: number; top: number; scrollX: number; scrollY: number } | undefined
let suppressClick = ''
const graph = computed(() => layoutGraph(props.nodes, props.edges))
const positions = computed(() => graph.value.positions.map(node => ({ ...node, ...moved.value[node.id] })))
const naturalWidth = computed(() => Math.max(graph.value.width, ...positions.value.map(node => node.x + nodeWidth + 24)))
const naturalHeight = computed(() => Math.max(graph.value.height, ...positions.value.map(node => node.y + nodeHeight + 24)))
const highlighted = computed(() => new Set(props.highlight))
const nextOnPath = computed(() => new Map(props.highlight?.slice(0, -1).map((id, index) => [id, props.highlight![index + 1]])))
const width = computed(() => Math.ceil(naturalWidth.value * zoom.value))
const height = computed(() => Math.ceil(naturalHeight.value * zoom.value))
const visible = ref({ x: 0, y: 0, width: 1, height: 1 })
let observer: ResizeObserver | undefined

function measure() {
  const element = viewport.value
  if (element) visible.value = {
    x: element.scrollLeft, y: element.scrollTop,
    width: Math.max(1, Math.min(width.value, element.clientWidth)),
    height: Math.max(1, Math.min(height.value, element.clientHeight)),
  }
}

function fitScale() {
  if (viewport.value) zoom.value = Math.min(1, Math.max(.35, (viewport.value.clientWidth - 2) / naturalWidth.value))
}
function fit() {
  autoFit = true
  fitScale()
  viewport.value?.scrollTo(0, 0)
  measure()
}
function changeZoom(by: number) {
  autoFit = false
  zoom.value = Math.max(.35, Math.min(1.75, zoom.value + by))
}

function beginMove(event: PointerEvent, node: { id: string; x: number; y: number }) {
  if (!props.movable || !event.isPrimary || event.button !== 0 || drag) return
  suppressClick = ''
  drag = { id: event.pointerId, nodeId: node.id, x: event.clientX, y: event.clientY, left: node.x, top: node.y,
    scrollX: viewport.value?.scrollLeft ?? 0, scrollY: viewport.value?.scrollTop ?? 0 }
  const handle = event.currentTarget as HTMLElement
  handle.setPointerCapture(event.pointerId)
}
function moveNode(event: PointerEvent) {
  if (!drag || event.pointerId !== drag.id) return
  const dx = event.clientX - drag.x, dy = event.clientY - drag.y
  if (!moving.value && Math.hypot(dx, dy) < 5) return
  moving.value = drag.nodeId
  setPosition(drag.nodeId, drag.left + (dx + (viewport.value?.scrollLeft ?? 0) - drag.scrollX) / zoom.value,
    drag.top + (dy + (viewport.value?.scrollTop ?? 0) - drag.scrollY) / zoom.value)
}
function endMove(event: PointerEvent) {
  if (drag?.id !== event.pointerId) return
  suppressClick = moving.value
  drag = undefined
  moving.value = ''
}
function setPosition(id: string, x: number, y: number) {
  moved.value = { ...moved.value, [id]: { x: Math.max(8, x), y: Math.max(8, y) } }
}
function activate(event: MouseEvent, id: string) {
  if (event.detail !== 0 && suppressClick === id) { suppressClick = ''; return }
  emit('select', id)
}
function nudge(event: KeyboardEvent, node: { id: string; x: number; y: number }) {
  if (!props.movable || !event.shiftKey) return
  const delta = { ArrowUp: [0, -20], ArrowDown: [0, 20], ArrowLeft: [-20, 0], ArrowRight: [20, 0] }[event.key]
  if (!delta) return
  event.preventDefault()
  setPosition(node.id, node.x + delta[0], node.y + delta[1])
}

function locate() {
  const term = query.value.trim().toLowerCase()
  if (!term) return
  const match = positions.value.find(node => (node.label + ' ' + node.id).toLowerCase().includes(term))
  if (!match) { locateNotice.value = '没有匹配的节点。'; return }
  locateNotice.value = ''
  emit('select', match.id)
  viewport.value?.scrollTo({ left: Math.max(0, match.x * zoom.value - 20), top: Math.max(0, match.y * zoom.value - 20) })
}

onMounted(() => {
  fit()
  let lastWidth = viewport.value?.clientWidth
  observer = new ResizeObserver(() => {
    const nextWidth = viewport.value?.clientWidth
    if (autoFit && nextWidth !== lastWidth) fitScale()
    lastWidth = nextWidth
    measure()
  })
  if (viewport.value) observer.observe(viewport.value)
})
onBeforeUnmount(() => observer?.disconnect())
watchEffect(() => { width.value; height.value; measure() }, { flush: 'post' })
function drawEdges() {
  const element = canvas.value
  if (!element) return
  const context = element.getContext('2d')
  if (!context) return
  const scale = zoom.value
  const geometry = graph.value
  const area = visible.value
  context.resetTransform()
  const pixelRatio = Math.min(2, window.devicePixelRatio || 1)
  context.clearRect(0, 0, element.width, element.height)
  context.setTransform(scale * pixelRatio, 0, 0, scale * pixelRatio, -area.x * pixelRatio, -area.y * pixelRatio)
  const theme = getComputedStyle(element)
  context.font = '11px system-ui'
  const coordinates = new Map(positions.value.map(node => [node.id, node]))
  for (const edge of geometry.edges) {
    const source = coordinates.get(edge.source)
    const target = coordinates.get(edge.target)
    if (!source || !target) continue
    const x = source.x + nodeWidth, y = source.y + nodeHeight / 2
    const endX = target.x, endY = target.y + nodeHeight / 2
    const bend = Math.max(24, Math.abs(endX - x) / 2)
    const accent = props.highlightLinks && nextOnPath.value.get(source.id) === target.id
    context.strokeStyle = theme.getPropertyValue(accent ? '--warning' : '--edge').trim() || (accent ? '#995b16' : '#668c81')
    context.lineWidth = accent ? 2.5 : 1.4
    context.beginPath()
    context.moveTo(x, y)
    context.bezierCurveTo(x + bend, y, endX - bend, endY, endX - 2, endY)
    context.lineTo(endX - 9, endY - 4)
    context.moveTo(endX - 2, endY)
    context.lineTo(endX - 9, endY + 4)
    context.stroke()
    if (edge.label) {
      context.fillStyle = theme.getPropertyValue('--muted').trim() || '#314f46'
      context.fillText(edge.label, (x + endX) / 2 - 15, (y + endY) / 2 - 5)
    }
  }
}
let frame = 0
watchEffect(() => {
  // Setting a canvas's backing dimensions clears it. Draw after Vue has updated those attributes.
  void [canvas.value, visible.value, positions.value, graph.value, zoom.value, nextOnPath.value, props.highlightLinks]
  cancelAnimationFrame(frame)
  frame = requestAnimationFrame(drawEdges)
}, { flush: 'post' })
onBeforeUnmount(() => cancelAnimationFrame(frame))
const pixelRatio = Math.min(2, window.devicePixelRatio || 1)
function watchTheme() {
  const shell = viewport.value?.closest('.desktop-console')
  if (!shell) return
  const themeObserver = new MutationObserver(measure)
  themeObserver.observe(shell, { attributes: true, attributeFilter: ['data-theme'] })
  return themeObserver
}
let themeObserver: MutationObserver | undefined
onMounted(() => { themeObserver = watchTheme() })
onBeforeUnmount(() => themeObserver?.disconnect())
</script>

<template>
  <div class="v2-graph">
    <div class="actions v2-toolbar">
      <button type="button" class="secondary" :disabled="zoom <= .35" @click="changeZoom(-.15)" aria-label="缩小图">−</button>
      <button type="button" class="secondary" :disabled="zoom >= 1.75" @click="changeZoom(.15)" aria-label="放大图">+</button>
      <button type="button" class="secondary" @click="fit">适配视口</button>
      <button v-if="movable" type="button" class="secondary" :disabled="!Object.keys(moved).length" @click="moved = {}; fit()">还原节点位置</button>
      <small>{{ Math.round(zoom * 100) }}% · {{ nodes.length }} 个节点</small>
      <div class="actions">
        <input v-model="query" type="search" name="node-query" autocomplete="off" aria-label="搜索节点" placeholder="节点名称或标识…" @input="locateNotice = ''" @keydown.enter.prevent="locate" />
        <button type="button" class="secondary" :disabled="!query.trim()" @click="locate">定位</button>
      </div>
      <span v-if="locateNotice" class="muted" role="status">{{ locateNotice }}</span>
    </div>
    <p v-if="movable" class="graph-move-hint muted">拖动节点可调整布局；键盘选中节点后，用 Shift + 方向键移动。</p>
    <div ref="viewport" class="graph-viewport" tabindex="0" aria-label="节点连线图，可滚动" @scroll="measure">
      <div class="graph-stage" :style="{ width: width + 'px', height: height + 'px' }">
        <canvas ref="canvas" :width="Math.round(visible.width * pixelRatio)" :height="Math.round(visible.height * pixelRatio)"
          :style="{ left: visible.x + 'px', top: visible.y + 'px', width: visible.width + 'px', height: visible.height + 'px' }" aria-hidden="true" />
        <div class="graph-nodes" :style="{ transform: 'scale(' + zoom + ')' }">
          <button v-for="node in positions" :key="node.id" type="button"
            :class="['graph-node', { 'graph-highlight': highlighted.has(node.id), 'graph-failed': node.status === 'ERROR', 'graph-retried': node.warning, 'is-movable': movable, 'is-moving': moving === node.id }]"
            :style="{ left: node.x + 'px', top: node.y + 'px', width: nodeWidth + 'px', height: nodeHeight + 'px' }"
            :aria-pressed="selected === node.id" :title="node.label + (node.caption ? ' · ' + node.caption : '')"
            @click="activate($event, node.id)" @keydown="nudge($event, node)"
            @pointerdown="beginMove($event, node)" @pointermove="moveNode" @pointerup="endMove" @pointercancel="endMove" @lostpointercapture="endMove">
            <strong>{{ node.label }}</strong>
            <span v-if="node.status" class="graph-node-state"><small :class="['badge', node.status]">{{ node.status }}</small><small v-if="node.warning && node.status !== 'ERROR'" class="graph-attempt-warning">曾失败</small></span>
            <small v-else>{{ node.caption }}</small>
          </button>
        </div>
      </div>
      <p v-if="!nodes.length" class="empty">暂无节点。</p>
    </div>
  </div>
</template>
