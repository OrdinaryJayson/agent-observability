<script setup lang="ts">
import { computed, ref } from 'vue'
import { ms } from '../utils/format'
import { timestamp } from '../utils/tree'
import type { LiveSpan } from './types'

const props = defineProps<{ spans: LiveSpan[]; selected?: string; through?: string }>()
const emit = defineEmits<{ select: [id: string] }>()
const zoom = ref(1)
const ranges = computed(() => {
  const byId = new Map(props.spans.map(span => [span.span_id, span]))
  const children = new Map<string | null, LiveSpan[]>()
  for (const span of props.spans) {
    const parent = span.parent_span_id && byId.has(span.parent_span_id) ? span.parent_span_id : null
    const siblings = children.get(parent) ?? []
    siblings.push(span)
    children.set(parent, siblings)
  }
  for (const siblings of children.values()) siblings.sort((a, b) => timestamp(a.start_time) - timestamp(b.start_time))
  const rows: { span: LiveSpan; start: number; end: number; depth: number }[] = []
  const visited = new Set<string>()
  function append(root: LiveSpan) {
    const pending = [{ span: root, depth: 0 }]
    while (pending.length) {
      const { span, depth } = pending.pop()!
      if (visited.has(span.span_id)) continue
      visited.add(span.span_id)
      const start = timestamp(span.start_time)
      rows.push({ span, depth, start, end: Math.max(start, timestamp(span.end_time ?? props.through ?? span.start_time)) })
      for (const child of (children.get(span.span_id) ?? []).slice().reverse()) pending.push({ span: child, depth: depth + 1 })
    }
  }
  for (const span of children.get(null) ?? []) append(span)
  for (const span of props.spans) append(span) // Keep incomplete or orphaned live data visible.
  return rows
})
const origin = computed(() => ranges.value.length ? Math.min(...ranges.value.map(row => row.start)) : 0)
const total = computed(() => ranges.value.length ? Math.max(...ranges.value.map(row => row.end)) - origin.value : 0)
const duration = computed(() => Math.max(1, total.value))
</script>

<template>
  <div class="actions v2-toolbar">
    <button class="secondary" aria-label="缩小瀑布图" @click="zoom = Math.max(1, zoom - 1)">−</button>
    <button class="secondary" aria-label="放大瀑布图" @click="zoom = Math.min(6, zoom + 1)">+</button>
    <span class="muted">相对首条 Span · {{ zoom }}×</span>
  </div>
  <p v-if="!ranges.length" class="empty">当前水位没有 Span。可切换到最新状态或调整回放位置。</p>
  <div v-else class="waterfall-viewport" tabindex="0" aria-label="Span 调用树与时间瀑布，可滚动">
    <div :style="{ minWidth: (540 * zoom) + 'px' }">
      <div class="waterfall-row waterfall-axis">
        <span>Span 调用树</span>
        <div><span v-for="i in 5" :key="i">{{ ms(total * (i - 1) / 4) }}</span></div>
        <span class="waterfall-duration">耗时</span>
      </div>
      <button v-for="row in ranges" :key="row.span.span_id" type="button" class="waterfall-row"
        :aria-pressed="selected === row.span.span_id" @click="emit('select', row.span.span_id)">
        <span class="waterfall-group" :style="{ paddingInlineStart: Math.min(5, row.depth) * 11 + 'px' }">
          <strong :title="row.span.span_name">{{ row.depth ? '↳ ' : '' }}{{ row.span.span_name }}</strong>
          <small :class="['badge', row.span.state]">{{ row.span.state }}</small>
        </span>
        <span class="waterfall-track">
          <span :class="['waterfall-bar', row.span.state]" :title="ms(row.end - row.start)"
            :style="{ left: ((row.start - origin) / duration * 100) + '%', width: ((row.end - row.start) / duration * 100) + '%' }"></span>
        </span>
        <span class="waterfall-duration">{{ row.span.end_time ? ms(row.end - row.start) : '进行中' }}</span>
      </button>
    </div>
  </div>
</template>
