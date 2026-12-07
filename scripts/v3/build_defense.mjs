import fs from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const repo = fileURLToPath(new URL('../../', import.meta.url))
const out = path.join(repo, 'reports', 'v3')
const build = path.join(repo, 'backend', 'var', 'v3-deck')
const modulePath = process.env.V3_ARTIFACT_TOOL_MODULE
const { Presentation, PresentationFile } = await import(modulePath ? pathToFileURL(modulePath).href : '@oai/artifact-tool')
const deck = Presentation.create({ slideSize: { width: 1280, height: 720 } })
const colors = {
  paper: '#F5F8FA', ink: '#172E44', muted: '#476278', dark: '#102B41',
  light: '#DEEAF3', teal: '#1A695E', mint: '#9CE0D3', red: '#9B402D', white: '#FFFFFF',
}
const font = 'Microsoft YaHei'
const mono = 'Consolas'
const noLine = { fill: 'none', width: 0 }

const evidence = JSON.parse(await fs.readFile(path.join(out, 'impact-evidence.json'), 'utf8'))
const gin = JSON.parse(await fs.readFile(path.join(out, 'gin-100k-raw.json'), 'utf8'))
const affected = evidence.affected_cases.join('、')
const home = 'http://127.0.0.1:5177/#/impact'
const trace = 'http://127.0.0.1:5177/#/analysis?run=' + evidence.trace_run_id

function measurement(variant) {
  const trial = gin.trials.find(t => t.variant === variant)
  const samples = gin.samples.filter(s => s.trial_id === trial.trial_id && !s.is_warmup)
  const median = (field) => {
    const values = samples.map(s => s.metrics[field]).sort((a, b) => a - b)
    return values.length % 2 ? values[Math.floor(values.length / 2)] : (values[values.length / 2 - 1] + values[values.length / 2]) / 2
  }
  if (samples.length !== 15 || samples.some(x => !x.correctness.passed)) throw new Error('Unexpected GIN evidence')
  return { elapsed: median('client_ms').toFixed(2), db: median('execution_ms').toFixed(2), kib: median('index_bytes') / 1024 }
}
const scan = measurement('no_gin')
const ginPath = measurement('gin_path_ops')

function text(slide, label, x, y, w, h, opts={}) {
  const shape = slide.shapes.add({
    name: opts.name || label.split('\n')[0].slice(0,80),
    geometry: 'textbox',
    position: { left:x, top:y, width:w, height:h },
    fill: opts.fill || 'none',
    line: noLine,
  })
  shape.text = label
  shape.text.style = {
    typeface: opts.font || font, fontSize: (opts.size || 20) + 'pt',
    bold: opts.bold || false, color: opts.color || colors.ink,
    insets: opts.insets || 0, autoFit: 'none', wrap:'square',
    verticalAlignment: opts.vertical || 'top', alignment: opts.align || 'left',
  }
  if (opts.link) shape.hyperlink = { uri: opts.link, isExternal: true }
  return shape
}

function newSlide(dark=false) {
  const slide = deck.slides.add()
  slide.background.fill = dark ? colors.dark : colors.paper
  return slide
}

function heading(slide, n, title, detail) {
  text(slide, n, 76, 54, 110, 28, {size:14,bold:true,color:colors.teal})
  text(slide, title, 76, 93, 1128, 74, {size:35,bold:true})
  if (detail) text(slide, detail, 77, 180, 1120, 50, {size:19,color:colors.muted})
}

{
  const s = newSlide(true)
  text(s, '研究生数据库课程设计   V3', 82, 65, 930, 36, {size:18,bold:true,color:colors.mint})
  text(s, '工作流运行追溯与\n数据版本影响分析', 78, 164, 1100, 224, {size:52,bold:true,color:colors.white})
  text(s, '案例：奖学金规则录错后，哪些结果需要重算？', 82, 450, 1100, 74, {size:25,color:colors.light})
  text(s, '现场演示一：打开运行轨迹', 84, 607, 610, 42, {size:19,bold:true,color:colors.mint,link:trace})
  s.speakerNotes.text = '0:00–0:50。我们做的是一个由 PostgreSQL 支撑的运行追溯系统。业务例子是奖学金核算：如果把收入上限从 6000 元误录成 3000 元，程序仍可能成功完成，但给出错误金额。老师需要核对的不只是流程是否跑完，而是哪些旧结果依赖这条被录错的资料。\n0:50–2:10 现场演示：切到运行轨迹，点“读取规则并核算”，展示执行成功和规则核算事件。说明从技术状态走向依据核查，然后切回第二页。'
}

{
  const s = newSlide()
  heading(s, '02', '运行绑定到具体资料版本', '规则修正后，旧报告仍指向当时真正读取的版本。')
  const columns = [
    ['规则版本','impact_rule_versions','规则标识 + 版本号唯一\n收入上限与发放金额'],
    ['批次用例与运行','impact_batch_items','批次内用例唯一\n固定计划读取的版本'],
    ['核算结果','impact_results','实际读取的版本与 Span\n记录核算金额'],
  ]
  for (const [i,[title, table, body]] of columns.entries()) {
    const x = 77 + i*385
    text(s,title,x,290,310,46,{size:27,bold:true})
    text(s,table,x,348,300,36,{size:17,font:mono,color:colors.teal})
    text(s,body,x,405,310,100,{size:18,color:colors.muted})
    if (i<2) text(s,'→',x+312,300,48,45,{size:27,color:colors.teal,align:'center'})
  }
  text(s,'核算节点从数据库读取规则；结果和终态轨迹在同一事务写入。',77,565,1118,54,{size:20,bold:true})
  text(s,'现场演示二：打开版本变更与影响工作台',77,639,900,37,{size:17,color:colors.teal,link:home})
  s.speakerNotes.text = '2:10–3:20。三个关键对象分别保存规则、计划和事实。批次用例记录该次 Run 固定的版本；执行节点拿到规则的收入门槛后实际计算。终态提交时核对日志中的证据，把实际版本、核算金额和节点一起保存。外键保证实际版本与绑定一致，规则及历史记录保留。\n3:20–5:40 现场演示：打开工作台，对照误录和基线。点“查询影响范围”，确认出现四个用例。打开提前真正运行的修正结果：四条重跑通过，其他用例标记未重跑。打开一条旧记录证明它仍引用误录版本。'
}

{
  const s = newSlide()
  heading(s,'03','影响查询只选中读取误录版本的用例','查询范围固定在原批次，影响集合来自持久化引用。')
  text(s,[
    'SELECT i.case_id, i.run_id',
    'FROM impact_results AS x',
    'JOIN impact_batch_items AS i',
    '  USING (run_id)',
    'WHERE i.batch_id = :batch',
    '  AND x.rule_version_id = :rule',
    'ORDER BY i.case_id;',
  ].join('\n'),76,263,665,319,{size:20,font:mono,fill:colors.dark,color:colors.white,insets:{left:26,right:22,top:20,bottom:10}})
  text(s,`${evidence.affected_count} / ${evidence.case_count}`,783,262,395,113,{size:59,bold:true,color:colors.teal})
  text(s,affected,784,386,405,49,{size:23,bold:true})
  text(s,`修正批次通过 ${evidence.corrected_passed}/${evidence.corrected_total}\n其余 ${evidence.unaffected_count} 条未重跑`,785,461,409,95,{size:20,color:colors.muted})
  text(s,'测试集预先标注应影响的用例；实际 SQL 返回集合与之完全一致。',77,630,1130,40,{size:17,color:colors.muted})
  s.speakerNotes.text = '5:40–7:20。WHERE 里的批次限定了检查对象，版本条件只取确实读取错误版本的运行。这里区分预先标注的答案与真实查询。真实返回 S01、S04、S07、S10，集合完全相等。重跑时服务再查一遍确认范围，利用事务和幂等记录避免重复建批次。旧报告继续保留。四条代替十二条只适用于这个例子，不能推广到所有变更。\n证据：reports/v3/impact-evidence.json；实现：backend/app/services/v3_impact.py；数据库：008_impact_workbench.sql。'
}

{
  const s = newSlide()
  heading(s,'04','GIN 降低了本次 JSONB 检索的耗时','独立 PostgreSQL 实验：100,000 Span，实际选择率 1%，两案均返回相同的 1,000 行。')
  const values = [
    ['方案','客户端中位数','数据库执行中位数'],
    ['无候选 GIN',scan.elapsed+' ms',scan.db+' ms'],
    ['GIN jsonb_path_ops',ginPath.elapsed+' ms',ginPath.db+' ms'],
  ]
  const cells = values.map((row, r) => row.map(value => ({
    runs: [{run:value,style:{typeface:font,fontSize:'19pt',bold:r===0,color:r===0 ? colors.white : colors.ink}}],
  })))
  const table = s.tables.add({rows:3,columns:3,left:76,top:252,width:1126,height:174,columnWidths:[470,328,328],values:cells})
  table.borders.assign({style:'solid',fill:'#CDDAE4',width:1})
  for (let r=0;r<3;r++) for (let c=0;c<3;c++) {
    const cell = table.getCell(r,c)
    cell.fill=r===0 ? colors.dark : r===2 ? '#E5F3EF' : colors.white
  }
  text(s,'执行计划',77,466,235,38,{size:20,bold:true,color:colors.teal})
  text(s,'Seq Scan   /   Bitmap Heap Scan + Bitmap Index Scan',77,511,1115,42,{size:19,font:mono})
  text(s,`候选索引占 ${ginPath.kib} KiB。每案 3 次预热、15 次正式测量，客户端耗时含取数与校验。`,77,614,1120,58,{size:16,color:colors.muted})
  s.speakerNotes.text = `7:20–9:20。这是另一条数据库证据：优化对象是 v2 日志里的 JSONB 属性查询，不是刚演示的 v3 影响查询。两种方案查询的是同一份数据和同一筛选条件，返回 1000 条，结果摘要一致。无候选 GIN 时计划包含顺序扫描；G​​IN 方案的计划包含 Bitmap Index Scan 和 Bitmap Heap Scan。每个方案先预热三次，再记录十五次。客户端中位数 ${scan.elapsed} 与 ${ginPath.elapsed} 毫秒还包括取数和哈希校验；单独测量的数据库执行中位数见第三列。新增索引约 ${ginPath.kib} KiB，并带来建索引、写入维护开销。结论限于这次实验的机器与查询分布。\n原始证据：reports/v3/gin-100k-raw.json，PostgreSQL 16，2026-11-23。`.replaceAll('\u200b','')
}

{
  const s = newSlide(true)
  text(s,'05   项目结论',82,63,1100,44,{size:18,bold:true,color:colors.mint})
  text(s,'一次规则修正的处理范围',78,126,1122,75,{size:40,bold:true,color:colors.white})
  text(s,`${evidence.case_count} → ${evidence.corrected_total}`,76,266,600,180,{size:93,bold:true,color:colors.mint})
  text(s,'固定场景中的全量用例与重跑用例',81,471,570,60,{size:18,color:colors.light})
  text(s,'每份报告保留它读取的规则版本。\n影响范围由 PostgreSQL 查询得到。\n新旧结果可以逐条核对。',657,308,538,188,{size:22,color:colors.white})
  text(s,'适用范围：记录了直接引用的规则变更',82,622,1120,43,{size:17,color:colors.light})
  s.speakerNotes.text = '9:20–10:00。本例把十二条全量用例缩到四条待重跑用例。关键是数据库能证明这四条的选择依据，并在重跑之后仍保存旧结果。这版覆盖直接引用变更。数据源全部变化或引用不完整时应增加校验范围。'
}

for (const [source,title,detail,link] of [
  ['trace.png','备用：真实运行轨迹','v3 核算用例沿用 v2 执行引擎和轨迹页。',trace],
  ['impact.png','备用：真实影响查询与修正结果','项目现场不可访问时使用。四个用例 ID 和对照结果来自实际运行。',home],
]) {
  const s = newSlide()
  text(s,title,76,46,1120,63,{size:33,bold:true})
  text(s,detail,77,118,1120,39,{size:16,color:colors.muted})
  s.images.add({
    blob: await fs.readFile(path.join(out,source)), contentType:'image/png',
    alt:detail, position:{left:80,top:173,width:1120,height:515},
    fit:'contain', hyperlink:{uri:link,isExternal:true},
  })
  s.speakerNotes.text = '备用页，不另计时间。截图来自本地 v3 实际运行的浏览器画面。'
}

await fs.mkdir(build,{recursive:true})
for (const [index, slide] of deck.slides.items.entries()) {
  const png = await deck.export({slide,format:'png',scale:1})
  await fs.writeFile(path.join(build,`slide-${index+1}.png`),new Uint8Array(await png.arrayBuffer()))
}
const candidate = path.join(build,'defense-draft.pptx')
await (await PresentationFile.exportPptx(deck)).save(candidate)
const skillDir = process.env.V3_SLIDE_SKILL
if (skillDir) {
  const tools = path.join(skillDir,'container_tools')
  const { finalizePresentation } = await import(pathToFileURL(path.join(tools,'artifact_tool_utils.mjs')).href)
  const result = await finalizePresentation({
    workspaceDir:repo, candidatePath:candidate, finalPath:path.join(out,'v3-defense-first-draft.pptx'),
    explicitTotalSlideCount:7, requiredNativeTableOwnerSlides:[4],
    fontPolicy:{basis:'design',families:[font,mono]},
    pythonExecutable:process.env.V3_SLIDE_PYTHON || 'python',
    integrityValidatorPath:path.join(tools,'inspect_presentation_package_integrity.py'),
    layoutValidatorPath:path.join(tools,'inspect_presentation_layout_geometry.py'),
    layoutArgs:['--expected-slide-size-emu','12192000,6858000','--require-native-table-slide','4'],
    verifyArtifactToolImport:true,
    receiptPath:path.join(build,'validation.json'),
  })
  console.log(JSON.stringify({path:result.finalPath, slides:7}))
} else {
  console.log(candidate)
}
