<script setup lang="ts">
import { computed } from 'vue'
import { count, ms } from '../utils/format'
import type { Json, JsonObject } from './types'

const props = defineProps<{ plan: JsonObject }>()
const rows = computed(() => {
  const root = props.plan.Plan
  const pending: { node: Json; depth: number }[] = root && !Array.isArray(root) ? [{ node: root, depth: 0 }] : []
  const result: { kind: string; target: string; rows: number | null; loops: number | null; elapsed: number | null; hits: number | null; reads: number | null; depth: number }[] = []
  while (pending.length) {
    const { node, depth } = pending.pop()!
    if (!node || typeof node !== 'object' || Array.isArray(node)) continue
    const metric = (key: string) => typeof node[key] === 'number' ? Number(node[key]) : null
    result.push({
      kind: String(node['Node Type'] ?? '未知节点'),
      target: [node['Relation Name'], node['Index Name']].filter(value => value != null).join(' / '),
      rows: metric('Actual Rows'), loops: metric('Actual Loops'), elapsed: metric('Actual Total Time'),
      hits: metric('Shared Hit Blocks'), reads: metric('Shared Read Blocks'),
      depth,
    })
    if (Array.isArray(node.Plans)) pending.push(...[...node.Plans].reverse().map(child => ({ node: child, depth: depth + 1 })))
  }
  return result
})
</script>

<template>
  <ol v-if="rows.length" class="v2-plan db-plan-tree" aria-label="PostgreSQL 执行计划树">
    <li v-for="(row, index) in rows" :key="index" :style="{ marginInlineStart: Math.min(7, row.depth) * 14 + 'px' }">
      <div><strong translate="no">{{ row.kind }}</strong><code v-if="row.target" translate="no">{{ row.target }}</code></div>
      <div class="db-plan-metric">
        <span v-if="row.rows !== null">输出 {{ count(row.rows) }} 行</span><span v-if="row.loops !== null">循环 {{ count(row.loops) }}</span>
        <span v-if="row.elapsed !== null">算子 {{ ms(row.elapsed) }} / 次</span>
        <span v-if="row.hits !== null || row.reads !== null">共享块命中 / 读入 {{ count(row.hits) }} / {{ count(row.reads) }}</span>
      </div>
    </li>
  </ol>
  <p v-else>该样本没有查询计划树。</p>
</template>
