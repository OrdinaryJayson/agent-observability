import { expect, test, type Page, type Route } from '@playwright/test'
import { join } from 'node:path'
import fixtures from '../../contracts/v2/examples.json' with { type: 'json' }
import v1 from '../../contracts/v1-http-examples.json' with { type: 'json' }

const ids = fixtures.ids
const second = fixtures.comparison.run_ids[1]
const stage = (kind: string, id: string) => `/#/${kind}?id=${id}`
const trace = `/#/analysis?run=${ids.run_id}`
async function capture(page: Page, filename: string) {
  if (process.env.V2_SCREENSHOT_DIR) await page.screenshot({ path: join(process.env.V2_SCREENSHOT_DIR, filename), fullPage: true })
}
function envelope(data: unknown) { return { data, message: 'success' } }
function pageOf(data: unknown[], cursor: string | null = null) {
  return { data, meta: { limit: 50, next_cursor: cursor, has_more: !!cursor } }
}
type Override = (path: string, method: string, url: URL, route: Route) => Promise<boolean | undefined> | boolean | undefined
async function mock(page: Page, override?: Override) {
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname
    const example = v1.endpoints.find(item => item.path === path && item.method === route.request().method())
    await route.fulfill(example ? { status: example.status, json: example.response } : { status: 404, json: v1.error })
  })
  await page.route('**/api/v2/**', async route => {
    const url = new URL(route.request().url())
    const path = url.pathname.slice('/api/v2'.length)
    const method = route.request().method()
    if (await override?.(path, method, url, route)) return
    const paths: Record<string, unknown> = {
      '/overview': envelope(fixtures.overview),
      '/workflows': pageOf([fixtures.workflow]),
      ['/workflows/' + ids.workflow_id]: envelope(fixtures.workflow),
      ['/workflows/' + ids.workflow_id + '/versions']: pageOf([fixtures.version]),
      ['/workflow-versions/' + ids.version_id]: envelope(fixtures.version),
      '/runs': pageOf([fixtures.run, { ...fixtures.run, run_id: second }]),
      ['/runs/' + ids.run_id]: envelope(fixtures.run),
      ['/runs/' + ids.run_id + '/snapshot']: envelope(fixtures.snapshot),
      ['/runs/' + ids.run_id + '/analysis']: envelope(fixtures.analysis),
      '/comparisons': envelope(fixtures.comparison),
      '/search/spans': pageOf([{ ...fixtures.snapshot.spans[0], run_id: ids.run_id, task_id: ids.task_id, trace_id: fixtures.run.trace_id }]),
      '/search/events': pageOf([{ ...fixtures.journal.find(item => item.kind === 'span.event')!.payload, run_id: ids.run_id, task_id: ids.task_id, trace_id: fixtures.run.trace_id }]),
      '/analytics/series': envelope([{ date: '2026-11-16', total_runs: 1 }]),
      '/analytics/aggregate-status': envelope(fixtures.aggregate_status),
      '/analytics/refresh': envelope(fixtures.aggregate_status),
      '/datasets': pageOf([fixtures.dataset]),
      ['/datasets/' + ids.dataset_id]: envelope(fixtures.dataset),
      '/experiments': pageOf([fixtures.experiment_results[0].experiment]),
      '/database/catalog': envelope({ tables: [{ name: 'runs', columns: [], indexes: [], constraints: [], size_bytes: 0 }], views: [] }),
      '/database/query-templates': envelope([]),
      '/audit': pageOf([{ audit_id: 1, action: 'PUBLISH', resource_type: 'workflow', resource_id: ids.workflow_id }]),
    }
    if (path === '/runs/' + ids.run_id + '/journal') {
      const after = Number(url.searchParams.get('after_seq'))
      const records = fixtures.journal.filter(item => item.seq > after)
      await route.fulfill({ json: { data: records, meta: { next_after_seq: 25, has_more: false, snapshot_seq: 25 } } })
    } else {
      await route.fulfill(path in paths ? { json: paths[path] } : { status: 404, json: { error: { message: '未登记的测试请求 ' + path } } })
    }
  })
}
function sse(record: (typeof fixtures.journal)[number]) {
  return `id: ${record.seq}\r\nevent: ${record.kind}\r\ndata: ${JSON.stringify(record)}\r\n\r\n`
}

test('桌面总览、顶部导航和资源入口', async ({ page }) => {
  const jsErrors: string[] = []
  page.on('pageerror', error => jsErrors.push(error.message))
  await mock(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '运行总览', exact: true })).toBeVisible()
  await expect(page.getByText('P95 执行耗时')).toBeVisible()
  await expect(page.getByRole('heading', { name: '状态分布' })).toBeVisible()
  await page.getByRole('button', { name: '浅色', exact: true }).click()
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.getByRole('button', { name: '深色', exact: true }).click()
  await capture(page, 'agent-overview-desktop.png')
  const nav = page.getByRole('navigation', { name: '主导航' })
  for (const [label, menu] of [['工作流', ''], ['运行中心', ''], ['轨迹分析', '轨迹工具'], ['日志检索', '轨迹工具'], ['运行对比', '轨迹工具'], ['数据库实验', '数据与资源'], ['数据与设计', '数据与资源']]) {
    if (menu) await nav.locator('summary').getByText(menu, { exact: true }).click()
    await nav.getByRole('link', { name: label, exact: true }).click()
    await expect(page.getByRole('heading', { name: label, exact: true })).toBeVisible()
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  }
  await nav.getByRole('link', { name: '回归诊断', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Agent 回归诊断' })).toBeVisible()
  await nav.locator('summary').getByText('数据与资源', { exact: true }).click()
  await nav.getByRole('link', { name: '任务与 Agent', exact: true }).click()
  await expect(page.getByRole('heading', { name: '任务管理' })).toBeVisible()
  await page.getByRole('navigation', { name: '资源类型' }).getByRole('link', { name: 'Agent', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Agent 管理' })).toBeVisible()
  await page.setViewportSize({ width: 1024, height: 768 })
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.goto('/#/quick')
  await expect(page.getByRole('heading', { name: '页面不存在' })).toBeVisible()
  expect(jsErrors).toEqual([])
})

test('工作流编辑、412 冲突保留编辑、422、校验定位和带 If-Match 发布', async ({ page }) => {
  let saves = 0
  let validations = 0
  let stored = structuredClone(fixtures.workflow)
  await mock(page, async (path, method, _url, route) => {
    if (path === '/workflows/' + ids.workflow_id && method === 'GET') {
      await route.fulfill({ json: envelope(stored) }); return true
    }
    if (path === '/workflows/' + ids.workflow_id && method === 'PATCH') {
      expect(route.request().headers()['if-match']).toBe(`"${stored.revision}"`)
      const body = route.request().postDataJSON()
      saves++
      if (saves === 1) {
        stored.revision++
        await route.fulfill({ status: 412, json: fixtures.errors['412'] }); return true
      }
      if (saves === 2) {
        await route.fulfill({ status: 422, json: { error: {
          code: 'VALIDATION_ERROR', message: 'Request validation failed',
          details: { fields: [{ location: ['body', 'name'], type: 'string_too_short' }] },
        } } }); return true
      }
      stored = { ...stored, ...body, revision: stored.revision + 1 }
      await route.fulfill({ json: envelope(stored) }); return true
    }
    if (path.endsWith('/validate')) {
      await route.fulfill({ json: envelope(++validations > 1 ? fixtures.validation : { valid: false, errors: [
        { code: 'WORKFLOW_INVALID', node_key: 'search_a', edge_index: null, path: '/nodes/1', message: '节点校验样例' },
        { code: 'UNKNOWN_ROLE', node_key: 'search_a', edge_index: null, path: '/nodes/1/role_key', message: '角色不存在' },
        { code: 'INVALID_ROUTE', node_key: null, edge_index: 0, path: '/edges/0/route', message: '路由不适用' },
        { code: 'INVALID_ROLE', node_key: null, edge_index: null, path: '/draft/roles/0/name', message: '角色名称无效' },
        { code: 'CYCLE', node_key: null, edge_index: null, path: '/edges', message: '依赖存在环' },
      ] }) }); return true
    }
    if (path.endsWith('/versions') && method === 'POST') {
      expect(route.request().headers()['if-match']).toBe(`"${stored.revision}"`)
      expect(route.request().postDataJSON().expected_definition_hash).toBe(fixtures.version.definition_hash)
      await route.fulfill({ status: 201, json: envelope(fixtures.version) }); return true
    }
  })
  await page.goto(stage('workflows', ids.workflow_id))
  await expect(page.locator('.graph-node')).toHaveCount(fixtures.workflow.draft.nodes.length)
  await page.getByLabel('工作流名称').fill('本地编辑')
  await page.getByRole('button', { name: '保存草稿', exact: true }).click()
  await expect(page.getByText(/草稿已被其他人更新/)).toBeVisible()
  await expect(page.getByLabel('工作流名称')).toHaveValue('本地编辑')
  await page.getByRole('button', { name: '载入服务器草稿' }).click()
  await expect(page.getByLabel('工作流名称')).toHaveValue(stored.name)
  await page.getByRole('button', { name: '保存草稿', exact: true }).click()
  await expect(page.getByRole('alert')).toBeVisible()
  await page.getByRole('button', { name: /VALIDATION_ERROR/ }).click()
  await expect(page.getByLabel('工作流名称')).toBeFocused()
  await expect(page.getByLabel('工作流名称')).toHaveAccessibleDescription('内容太短。')
  await page.getByRole('button', { name: '保存草稿', exact: true }).click()
  await expect(page.getByText('草稿已保存。')).toBeVisible()
  await expect(page.getByLabel('工作流名称')).not.toHaveAttribute('aria-invalid', 'true')
  await page.getByRole('button', { name: '校验草稿' }).click()
  await page.getByRole('button', { name: /WORKFLOW_INVALID/ }).click()
  await expect(page.locator('#workflow-node-editor')).toBeFocused()
  const nodeRole = page.getByLabel('角色', { exact: true })
  await page.getByRole('button', { name: /UNKNOWN_ROLE/ }).click()
  await expect(nodeRole).toBeFocused()
  await expect(nodeRole).toHaveAttribute('aria-invalid', 'true')
  await expect(nodeRole).toHaveAccessibleDescription('角色不存在')
  await page.locator('summary').filter({ hasText: '依赖连线' }).click()
  await page.getByRole('button', { name: /INVALID_ROUTE/ }).click()
  await expect(page.getByLabel('路由').first()).toBeFocused()
  await expect(page.getByLabel('路由').first()).toHaveAccessibleDescription('路由不适用')
  await page.getByRole('button', { name: /INVALID_ROLE/ }).click()
  await expect(page.getByLabel('角色名称').first()).toBeFocused()
  await expect(page.getByLabel('角色名称').first()).toHaveAccessibleDescription('角色名称无效')
  await expect(page.getByText('CYCLE · 依赖存在环')).toBeVisible()
  await expect(page.getByRole('button', { name: '发布已保存草稿' })).toBeDisabled()
  await page.getByRole('button', { name: '校验草稿' }).click()
  await expect(page.getByText('工作流语义校验通过。')).toBeVisible()
  await expect(nodeRole).not.toHaveAttribute('aria-invalid', 'true')
  await page.getByRole('button', { name: '发布已保存草稿' }).click()
  await expect(page.getByRole('heading', { name: /版本 1 · 只读/ })).toBeVisible()
  await page.getByRole('button', { name: '复制版本为新草稿' }).click()
  await expect(page.getByLabel('工作流名称')).toHaveValue('工作流副本')
})

test('运行丢 ACK 后带相同键与参数重试，取消与完成竞态可读', async ({ page }) => {
  const submissions: { key: string; body: unknown }[] = []
  await mock(page, async (path, method, _url, route) => {
    if (path === '/runs' && method === 'GET') {
      await route.fulfill({ json: pageOf([fixtures.running_snapshot.run]) }); return true
    }
    if (path.endsWith('/cancel')) {
      await route.fulfill({ json: envelope({ accepted: false, already_terminal: true, run: fixtures.run }) }); return true
    }
    if (path.startsWith('/tasks/') && path.endsWith('/runs')) {
      submissions.push({ key: route.request().headers()['idempotency-key'], body: route.request().postDataJSON() })
      if (submissions.length === 1) await route.abort('failed')
      else if (submissions.length === 2) await route.fulfill({ status: 409, json: fixtures.errors['409'] })
      else await route.fulfill({ status: 202, json: fixtures.accepted })
      return true
    }
  })
  await page.goto('/#/run-center?version=' + ids.version_id)
  await page.getByRole('button', { name: '取消运行' }).click()
  await expect(page.getByText('运行已先进入终态。')).toBeVisible()
  await page.getByLabel('选择 Task').selectOption({ label: '联调样例' })
  await page.getByLabel('无绑定模拟').check()
  await page.getByRole('button', { name: '提交运行', exact: true }).click()
  await expect(page.getByRole('button', { name: '重试同一次提交' })).toBeEnabled()
  await page.reload()
  await page.getByRole('button', { name: '重试同一次提交' }).click()
  await expect(page.getByRole('alert')).toBeVisible()
  await page.getByRole('button', { name: '重试同一次提交' }).click()
  await expect(page).toHaveURL(/#\/analysis\?run=/)
  expect(submissions[0].key).toMatch(/^[A-Za-z0-9_-]{8,100}$/)
  expect(submissions[0]).toEqual(submissions[1])
  expect(submissions[1]).toEqual(submissions[2])
})

test('SSE 重复、跳号、断线和 410 后从水位恢复，回放可定位', async ({ page }) => {
  let connections = 0
  let snapshots = 0
  const cursors: string[] = []
  const journal = fixtures.journal
  await mock(page, async (path, _method, url, route) => {
    if (path.endsWith('/snapshot')) {
      snapshots++
      await route.fulfill({ json: envelope(connections >= 3 ? fixtures.snapshot : fixtures.running_snapshot) }); return true
    }
    if (path.endsWith('/stream')) {
      connections++
      const after = Number(url.searchParams.get('after_seq'))
      cursors.push(String(after))
      if (connections === 2) await route.fulfill({ status: 410, json: fixtures.errors['410'] })
      else {
        const event = journal.find(item => item.seq === after + 2)!
        const duplicate = journal.find(item => item.seq === after)!
        const last = journal.at(-1)!
        await route.fulfill({ contentType: 'text/event-stream', body: connections === 1
          ? sse(duplicate) + sse(event) + 'event: stream.error\n\ndata: {}\n\n'
          : sse(last) })
      }
      return true
    }
  })
  await page.goto(trace)
  await expect(page.locator('.v2-run-summary')).toContainText('已结束 · seq 25')
  await page.setViewportSize({ width: 1440, height: 900 })
  await capture(page, 'agent-v2-trace-desktop.png')
  expect(cursors).toEqual(['8', '10', '8'])
  expect(snapshots).toBe(3)
  await page.getByRole('button', { name: '事件 / 回放' }).click()
  await expect(page.locator('.v2-scroll tbody tr')).toHaveCount(25)
  const event = page.getByRole('button', { name: '10', exact: true })
  await event.click()
  const drawer = page.getByRole('dialog', { name: '节点和 Span 详情' })
  await expect(drawer).toBeVisible()
  await expect(drawer.getByRole('button', { name: '关闭详情' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()
  await expect(event).toBeFocused()
  await page.getByRole('button', { name: '时间瀑布' }).click()
  await expect(page.locator('.waterfall-axis')).toBeVisible()
  const spanRow = page.locator('button.waterfall-row').first()
  await spanRow.click()
  await expect(drawer).toBeVisible()
  await drawer.getByRole('button', { name: '关闭详情' }).click()
  await expect(spanRow).toBeFocused()
  await page.getByRole('button', { name: '耗时分析' }).click()
  await expect(page.getByText('理论关键路径', { exact: true })).toBeVisible()
})

test('拓扑显示 50 节点并保留 500 Span，LEGACY 切换为静态详情', async ({ page }) => {
  const definition = structuredClone(fixtures.version.definition)
  definition.nodes = Array.from({ length: 50 }, (_, index) => ({
    ...definition.nodes[0], node_key: 'n' + index, name: '节点 ' + index,
  }))
  definition.edges = Array.from({ length: 49 }, (_, index) => ({ source: 'n' + index, target: 'n' + (index + 1), route: 'ALWAYS' as const }))
  const spans = Array.from({ length: 500 }, (_, index) => ({
    ...fixtures.snapshot.spans[0], span_id: (index + 1).toString(16).padStart(16, '0'), span_name: 'Span ' + index,
    parent_span_id: index ? '0000000000000001' : null, node_key: index ? 'n' + index % 50 : null,
  }))
  let legacy = false
  await mock(page, async (path, _method, _url, route) => {
    if (path === '/runs/' + ids.run_id && legacy) {
      await route.fulfill({ json: envelope({ ...fixtures.run, mode: 'LEGACY', version_id: null }) }); return true
    }
    if (path.startsWith('/workflow-versions/')) {
      await route.fulfill({ json: envelope({ ...fixtures.version, definition }) }); return true
    }
    if (path.endsWith('/snapshot')) {
      await route.fulfill({ json: envelope({ ...fixtures.snapshot, spans, seq: 0, run: { ...fixtures.run, span_count: 500, last_seq: 0 } }) }); return true
    }
  })
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(trace)
  await expect(page.locator('.graph-node')).toHaveCount(50)
  await page.getByRole('button', { name: 'Span 归属树' }).click()
  await expect(page.locator('.graph-node')).toHaveCount(500)
  await page.getByLabel('搜索节点').fill('Span 499')
  await page.getByRole('button', { name: '定位', exact: true }).click()
  const drawer = page.getByRole('dialog', { name: '节点和 Span 详情' })
  await expect(drawer.getByRole('heading', { name: 'n49', exact: true })).toBeVisible()
  await expect.poll(async () => {
    const [box, graph] = await Promise.all([drawer.boundingBox(), page.locator('.graph-viewport').boundingBox()])
    return !!box && !!graph && graph.x + graph.width <= box.x && box.x + box.width <= 1440
  }).toBe(true)
  await page.keyboard.press('Escape')
  const firstSpan = page.locator('.graph-node').first()
  await firstSpan.focus()
  await page.keyboard.press('Enter')
  await expect(drawer).toBeVisible()
  await expect.poll(async () => (await drawer.boundingBox())?.width).toBeLessThan(700)
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.keyboard.press('Escape')
  await expect(firstSpan).toBeFocused()
  legacy = true
  await page.reload()
  await expect(page.getByText(/LEGACY · 静态轨迹/)).toBeVisible()
  await expect(page.getByRole('button', { name: '事件 / 回放' })).toHaveCount(0)
})

test('拖动单个拓扑节点，键盘可移动且点击仍可打开', async ({ page }) => {
  await mock(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(trace)
  const node = page.locator('.graph-node').first()
  await expect(node).toBeVisible()
  const before = (await node.boundingBox())!
  const other = page.locator('.graph-node').nth(1)
  const untouched = (await other.boundingBox())!
  const canvas = page.locator('.graph-viewport canvas')
  const initialLinks = await canvas.evaluate(el => (el as HTMLCanvasElement).toDataURL())
  await page.mouse.move(before.x + 15, before.y + 15)
  await page.mouse.down()
  await page.mouse.move(before.x + 87, before.y + 39, { steps: 6 })
  await page.mouse.up()
  await expect.poll(async () => Math.round((await node.boundingBox())!.x - before.x)).toBe(72)
  expect(await other.boundingBox()).toEqual(untouched)
  await expect.poll(() => canvas.evaluate(el => (el as HTMLCanvasElement).toDataURL())).not.toBe(initialLinks)
  await expect.poll(() => canvas.evaluate(el => {
    const { width, height } = el as HTMLCanvasElement
    return (el as HTMLCanvasElement).getContext('2d')!.getImageData(0, 0, width, height).data.some((value, index) => index % 4 === 3 && value > 0)
  })).toBe(true)
  await expect(page.getByRole('dialog', { name: '节点和 Span 详情' })).toBeHidden()
  await node.focus()
  await page.keyboard.press('Shift+ArrowRight')
  await expect.poll(async () => Math.round((await node.boundingBox())!.x - before.x)).toBe(92)
  await page.getByRole('button', { name: '还原节点位置' }).click()
  await expect.poll(async () => Math.round((await node.boundingBox())!.x - before.x)).toBe(0)
  await node.click()
  await expect(page.getByRole('dialog', { name: '节点和 Span 详情' })).toBeVisible()
})

test('检索游标与分享条件，以及同版本运行对比', async ({ page }) => {
  const seen: string[] = []
  const log = fixtures.journal.find(item => item.kind === 'span.event')!
  await mock(page, async (path, _method, url, route) => {
    if (path === '/search/events') {
      seen.push(url.search)
      await route.fulfill({ json: pageOf([{ ...log.payload, run_id: ids.run_id }], url.searchParams.get('cursor') ? null : 'opaque-token') })
      return true
    }
  })
  await page.goto('/#/search')
  await page.getByLabel('Run ID').fill(ids.run_id)
  await page.getByRole('button', { name: '检索', exact: true }).click()
  await expect(page).toHaveURL(/run_id=/)
  await page.getByRole('button', { name: '下一页' }).click()
  expect(seen.at(-1)).toContain('cursor=opaque-token')
  expect(seen.at(-1)).toContain('run_id=' + ids.run_id)
  await page.reload()
  await expect(page.getByLabel('Run ID')).toHaveValue(ids.run_id)
  await page.getByRole('link', { name: '定位轨迹' }).click()
  await expect(page.getByLabel('节点和 Span 详情')).toBeVisible()
  const nav = page.getByRole('navigation', { name: '主导航' })
  await nav.locator('summary').getByText('轨迹工具', { exact: true }).click()
  await nav.getByRole('link', { name: '运行对比', exact: true }).click()
  await page.getByLabel('选择 ' + ids.run_id).check()
  await page.getByLabel('选择 ' + second).check()
  await page.getByRole('button', { name: '比较 2 个 Run' }).click()
  await expect(page.getByRole('heading', { name: '对比结果 · REALTIME' })).toBeVisible()
})

test('六类实验保持冻结参数，查看样本和导出，数据目录及审计可访问', async ({ page }) => {
  let index = 0
  const submitted: unknown[] = []
  const baseline = fixtures.experiment_results[0].experiment
  const alternative = {
    ...baseline, experiment_id: '77777777-7777-4777-8777-777777777778',
    config: { ...baseline.config, parameters: { query: 'TRACE', selectivity: 0.1 } },
  }
  await mock(page, async (path, method, url, route) => {
    const result = fixtures.experiment_results[index]
    if (path === '/experiments' && method === 'POST') {
      submitted.push(route.request().postDataJSON())
      expect(route.request().headers()['idempotency-key']).toBeTruthy()
      await route.fulfill({ status: 202, json: envelope(result.experiment) }); return true
    }
    if (path === '/experiments' && method === 'GET') {
      await route.fulfill({ json: pageOf([baseline, alternative]) }); return true
    }
    if (path === '/experiments/' + result.experiment.experiment_id) {
      await route.fulfill({ json: envelope(result.experiment) }); return true
    }
    if (path.endsWith('/trials')) { await route.fulfill({ json: pageOf(result.trials) }); return true }
    if (path.endsWith('/samples')) {
      await route.fulfill({ json: pageOf(result.samples.filter(row => row.trial_id === url.searchParams.get('trial_id'))) }); return true
    }
    if (path.endsWith('/export')) { await route.fulfill({ contentType: 'text/csv', body: 'sample\n' }); return true }
  })
  for (const [i, request] of fixtures.experiment_requests.entries()) {
    index = i
    await page.goto('/#/experiments')
    await page.getByLabel('数据集', { exact: true }).selectOption(ids.dataset_id)
    await page.getByLabel('案例', { exact: true }).selectOption(request.case_code)
    await page.getByRole('button', { name: '提交实验' }).click()
    await expect(page.getByRole('heading', { name: '方案结果' })).toBeVisible()
    await page.getByRole('button', { name: resultVariant(i), exact: true }).click()
    await page.getByRole('button', { name: '样本 0', exact: true }).click()
    await expect(page.getByText('全部指标与正确性证据')).toBeVisible()
    if (i === 0) {
      await page.getByRole('button', { name: '设为对照样本' }).click()
      await page.getByRole('button', { name: fixtures.experiment_results[0].trials[1].variant, exact: true }).click()
      await page.getByRole('button', { name: '样本 0', exact: true }).click()
      await expect(page.getByRole('list', { name: 'PostgreSQL 执行计划树' })).toHaveCount(2)
      if (process.env.V2_SCREENSHOT_DIR) {
        await page.setViewportSize({ width: 1440, height: 900 })
        await page.locator('.db-plan-grid').screenshot({ path: join(process.env.V2_SCREENSHOT_DIR, 'experiment-plan-contract.png') })
      }
      await page.getByRole('button', { name: '计划 JSON' }).click()
      await expect(page.getByRole('list', { name: 'PostgreSQL 执行计划树' })).toHaveCount(0)
    }
  }
  expect(submitted).toEqual(fixtures.experiment_requests)
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出 CSV' }).click()
  expect((await download).suggestedFilename()).toMatch(/\.csv$/)
  index = 0
  await page.goto('/#/experiments')
  await page.getByText('对比历史实验参数', { exact: true }).click()
  await page.getByLabel(new RegExp(baseline.experiment_id)).check()
  await page.getByLabel(new RegExp(alternative.experiment_id)).check()
  await page.getByRole('button', { name: '读取方案并对比' }).click()
  await page.getByLabel('横轴').selectOption('selectivity')
  await expect(page.locator('.v2-sweep-point')).toHaveCount(6)
  await page.goto('/#/data')
  await page.getByRole('button', { name: '数据库结构' }).click()
  await expect(page.getByRole('heading', { name: /^runs\b/ })).toBeVisible()
  await page.getByRole('button', { name: '操作审计' }).click()
  await expect(page.getByRole('cell', { name: 'PUBLISH' })).toBeVisible()
})

function resultVariant(index: number) { return fixtures.experiment_results[index].trials[0].variant }

test('回归诊断优先打开已完成批次，空库仅准备一次演示', async ({ page }) => {
  await mock(page)
  const completed = { batch_id: 'complete', title: '已保存演示', workflow: '双路检索', baseline_version: 1,
    candidate_version: 2, is_demo: true, is_complete: true, created_at: '2026-11-16T10:00:00Z' }
  const pending = { ...completed, batch_id: 'pending', is_complete: false }
  let available = [pending, completed]
  let posts = 0
  await page.route(/\/api\/v4\/regression(?:\/|$)/, async route => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/demo')) {
      posts++
      expect(route.request().headers()['idempotency-key']).toBe('regression-starter-demo-v1')
      available = [completed]
      return route.fulfill({ json: envelope({ batch_id: completed.batch_id }) })
    }
    if (path.endsWith('/regression')) return route.fulfill({ json: envelope({ batches: available, versions: [] }) })
    expect(path).toMatch(/\/batches\/complete$/)
    return route.fulfill({ json: envelope({ batch: completed, pairs: [], regressed: false, nodes: [], unaligned_nodes: [],
      metrics: { complete: 0, baseline_success: 24, candidate_success: 24, successful_pairs: 24,
        baseline_p95_ms: 590, candidate_p95_ms: 990, baseline_queue_p95_ms: 0, candidate_queue_p95_ms: 0 },
    }) })
  })
  await page.goto('/')
  await page.getByRole('navigation', { name: '主导航' }).getByRole('link', { name: '回归诊断' }).click()
  await expect(page).toHaveURL(/batch=complete$/)
  await expect(page.locator('.reg-metrics')).toContainText('590.0')
  expect(posts).toBe(0)
  available = []
  await page.goto('/#/regression')
  await expect(page).toHaveURL(/batch=complete$/)
  await expect(page.locator('.reg-metrics')).toBeVisible()
  await page.goto('/#/regression')
  await expect(page.locator('.reg-metrics')).toContainText('990.0')
  expect(posts).toBe(1)
})
