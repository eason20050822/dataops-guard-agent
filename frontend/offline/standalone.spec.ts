import { expect, test as base } from '@playwright/test'
import { copyFile, readFile } from 'node:fs/promises'
import { pathToFileURL } from 'node:url'
import type { Demo, Dialogue, RealReport } from '../src/domain'
import type { Study } from '../src/contracts/types'
import { unzipSync } from 'fflate'

const test = base.extend<{ file: string }>({
  file: async ({ page, context }, use, info) => {
    // Copy just the HTML, including spaces and non-ASCII characters in its new path.
    const path = info.outputPath('面试 #1 DataOps.html')
    await copyFile('standalone/DataOps-GuardAgent.html', path)
    const file = pathToFileURL(path)
    const issues: string[] = []
    context.on('request', (r) => {
      const url = new URL(r.url())
      // Edge opens its own downloads panel for CSV and JSON. Only the panel's
      // internal resources are exempt, never app, network or file requests.
      if (
        url.protocol === 'edge:' &&
        !r.isNavigationRequest() &&
        r.frame().page() !== page &&
        r.frame().url().startsWith('edge://downloads-hub/')
      )
        return
      if (url.protocol !== 'file:' || url.pathname !== file.pathname || !r.isNavigationRequest())
        issues.push(r.url().slice(0, 160))
    })
    page.on('pageerror', (e) => issues.push(e.message))
    page.on('console', (m) => {
      if (m.type() === 'error') issues.push(m.text())
    })
    await use(file.href)
    expect(await page.evaluate(() => navigator.onLine)).toBe(false)
    expect(issues, 'Only the HTML document itself may be read').toEqual([])
  },
})

test('the root HTML and both ZIPs contain the same self-contained bytes', async () => {
  const name = 'DataOps-GuardAgent.html'
  const bytes = await readFile('standalone/' + name)
  expect(bytes.equals(await readFile('../standalone/' + name))).toBe(true)
  for (const folder of ['standalone', '../standalone']) {
    const unzipped = unzipSync(await readFile(folder + '/DataOps-GuardAgent.zip'))
    expect(Object.keys(unzipped)).toEqual([name])
    expect(bytes.equals(unzipped[name])).toBe(true)
  }
})

test('standalone includes semantic diagnostics, red scenarios and measured pairs without requests', async ({
  page,
  file,
}) => {
  await page.setViewportSize({ width: 375, height: 800 })
  await page.goto(file + '#/ask')
  await page.getByRole('button', { name: '契约审计实验室' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.locator('.ct-multiplied')).toContainText('704 行 / 692 个唯一主键')
  await dialog.getByRole('button', { name: '改写丢了条件' }).click()
  await expect(dialog.locator('.ct-bad')).toContainText('剔除测试账号')
  await expect(dialog.locator('.ct-diff')).toContainText('users.is_test = 0')
  await dialog.getByRole('link', { name: '查看真机对照' }).click()
  const report: Study = JSON.parse((await page.locator('#replay-v3').textContent())!)
  const matrix = page.getByRole('region', { name: '逐题执行准确率' })
  await expect(matrix.getByRole('button')).toHaveCount(45)
  await expect(page.locator('.v3-hit strong').last()).toHaveText(
    report.summary.splits.original.arms.full.correct + '/15',
  )
  await page.getByRole('button', { name: '冻结后盲题 · 15' }).click()
  await expect(page.locator('.v3-hit strong').last()).toHaveText(
    report.summary.splits.blind.arms.full.correct + '/15',
  )
  await page.getByRole('group', { name: 'C 组逐题结果' }).getByRole('button', { name: /H11/ }).click()
  const h11 = report.cases.find((c) => c.id === 'H11')!
  await expect(page.locator('.v3-resolved')).toContainText(h11.resolved)
  await expect(page.locator('.v3-resolved .carry')).toHaveCount(h11.contract.inherited.length)
  await expect(page.locator('.v3-arms button')).toHaveCount(3)
  await page.getByRole('button', { name: 'S09', exact: true }).click()
  await expect(page.locator('.v3-red li').nth(2)).toContainText('数仓下发 0 次')
  await expect(page.locator('.v3-red')).toContainText('2 → 2 → 3')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true)
})

test('the portable build contains all public data, local fonts, artwork and licenses', async ({
  page,
  file,
}) => {
  await page.goto(file + '?live=1&port=8000')
  await page.getByRole('button', { name: '离线回放' }).click()
  await page.getByText('项目与第三方开源许可').click()
  const notices = page.getByRole('dialog').locator('pre')
  for (const label of [
    'Copyright (c) 2026 eason20050822',
    'lucide-react',
    '@fontsource-variable/manrope',
    '@fontsource/ibm-plex-mono',
  ])
    await expect(notices).toContainText(label)
  await expect(page.locator('a[href^="http"], script[src], link[rel="stylesheet"]')).toHaveCount(0)
  for (const name of ['demo', 'library', 'eval', 'conversations', 'real-llm', 'contracts', 'v3']) {
    const record = await page.locator('#replay-' + name).textContent()
    expect(JSON.parse(record!)).toEqual(
      JSON.parse(await readFile('public/data/' + name + '.json', 'utf8')),
    )
  }
  const assets = await page.evaluate(async () => {
    await document.fonts.ready
    return {
      logos: [...document.images].map((img) => img.src.startsWith('data:') && img.naturalWidth > 0),
      fonts: [...document.fonts]
        .filter((font) => font.status === 'loaded')
        .map((font) => font.family),
    }
  })
  expect(assets.logos).toEqual([true, true])
  expect(assets.fonts).toEqual(expect.arrayContaining(['Manrope Variable', 'IBM Plex Mono']))
})

test('the cash bridge, order evidence, CSV and clarification work from file URLs', async ({
  page,
  file,
}) => {
  await page.goto(file)
  await expect(page.locator('.bi-canvas .recharts-surface')).toBeVisible()
  await expect(page.locator('.proof-track li')).toHaveCount(5)
  await page.getByRole('button', { name: '净额拆解', exact: true }).click()
  const bridge = page.getByRole('group', { name: '净 GMV 变动瀑布图' })
  await expect(bridge.locator('.cash-head')).toContainText('−¥75,950.27')
  const csv = page.waitForEvent('download')
  await page.getByRole('button', { name: '下载 CSV' }).click()
  expect(await readFile(await (await csv).path(), 'utf8')).toContain('382137.53')
  await page.getByLabel('切换分析维度').selectOption({ label: '批次与商品' })
  await expect(page.locator('.data-grid tbody tr').first()).toContainText('E25Q4')
  await page.getByRole('tab', { name: 'SQL 审计' }).click()
  await expect(page.locator('pre[aria-label="SQL 代码"]')).toContainText('ROW_NUMBER()')
  await page.getByRole('button', { name: '示例问题', exact: true }).click()
  await expect(page.locator('.example-scroll button')).toHaveCount(66)
  await page.getByLabel('搜索示例').fill('C02')
  await page.locator('.example-scroll button').first().click()
  await expect(page.getByRole('tab', { name: /SQL 审计/ })).toContainText('0')
  await page.getByRole('button', { name: /只计部分退款订单/ }).click()
  await expect(page.locator('.kpi-value').first()).toContainText('2,008.45')
})

test('all 15 security decisions match the recorded layer, rule and fingerprint', async ({
  page,
  file,
}) => {
  const demo: Demo = JSON.parse(await readFile('public/data/demo.json', 'utf8'))
  await page.goto(file + '#/security?case=R04')
  await page.getByRole('button', { name: '回放全部 15 项' }).click()
  const status = page.getByRole('region', { name: '本轮演练进度' })
  await expect(status.getByRole('status')).toHaveText('本轮完成 15/15已拦截 15层级符合预期 15', {
    timeout: 12000,
  })
  const log = page.getByRole('region', { name: '审计记录' })
  await log.getByRole('checkbox', { name: '只看拦截' }).check()
  await log.getByRole('button', { name: '查看更多记录' }).click()
  await expect(log.locator('summary')).toHaveCount(15)
  for (const { run } of demo.attacks) {
    const entry = log.locator('details').filter({ hasText: run.id })
    await expect(entry.locator('summary code')).toHaveText([run.audit!.code, run.audit!.fingerprint])
  }
})

test('the catalog, foreign keys and browser-only feedback survive offline navigation', async ({
  page,
  file,
}) => {
  await page.goto(file)
  await page.getByRole('button', { name: '赞同并记住' }).click()
  await expect(page.getByRole('button', { name: '已存入记忆' })).toBeDisabled()
  await page.getByRole('link', { name: '口径与记忆' }).click()
  await expect(page.getByRole('group', { name: '指标目录' }).getByRole('button')).toHaveCount(47)
  await page.getByRole('searchbox', { name: /搜索指标/ }).fill('有效流水')
  const detail = page.getByRole('article', { name: '口径详情' })
  await expect(detail).toContainText('有效 GMV')
  await detail.getByRole('button', { name: /refunds$/ }).click()
  await expect(page.getByRole('group', { name: '实体关系图' }).getByRole('button')).toHaveCount(8)
  await page.getByRole('tab', { name: /长期记忆/ }).click()
  await page.reload()
  await page.getByRole('button', { name: '删除记忆' }).click()
  await page.getByRole('button', { name: '确认删除' }).click()
  await expect(page.getByRole('heading', { name: '还没有保存的记忆' })).toBeVisible()
})

test('the evaluation, memory curve and exact report download work on a phone', async ({
  page,
  file,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(file + '#/eval?case=M08&arch=full')
  await expect(page.getByRole('textbox', { name: '搜索评测题' })).toHaveValue('M08')
  await expect(page.locator('.ev-kpis')).toContainText('35 / 35')
  await page.getByRole('button', { name: '回放纠偏实验' }).click()
  const trial = page.getByRole('dialog', { name: '纠偏实验回放' })
  await expect(trial.getByRole('radio')).toHaveCount(6)
  await trial.getByRole('radio').last().click()
  await expect(trial).toContainText('30 / 35')
  await expect(trial).toContainText('35 / 35')
  await page.keyboard.press('Escape')
  const json = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出 JSON' }).click()
  expect(JSON.parse(await readFile(await (await json).path(), 'utf8'))).toEqual(
    JSON.parse(await readFile('public/data/eval.json', 'utf8')),
  )
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test('blocked browser storage keeps feedback for the open tab and says so', async ({
  page,
  file,
}) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, 'localStorage', {
      get() {
        throw new DOMException('Unavailable', 'SecurityError')
      },
    })
  })
  await page.goto(file)
  await page.getByRole('button', { name: '赞同并记住' }).click()
  await expect(page.getByText(/浏览器存储不可用/)).toBeVisible()
  await page.getByRole('link', { name: '口径与记忆' }).click()
  await page.getByRole('tab', { name: /长期记忆/ }).click()
  await expect(page.getByRole('button', { name: '删除记忆' })).toBeVisible()
})

test('all three conversation recordings work without an endpoint, including refusal and recovery', async ({
  page,
  file,
}) => {
  await page.goto(file)
  const recordings: Dialogue[] = JSON.parse(
    (await page.locator('#replay-conversations').textContent())!,
  )
  expect(recordings).toHaveLength(3)
  for (const group of recordings) {
    await page.getByRole('button', { name: new RegExp(group.title) }).click()
    const question = page.getByLabel('输入经营问题')
    for (const [index, step] of group.turns.entries()) {
      if (index) await page.getByRole('button', { name: '继续回放' }).click()
      await expect(question).toHaveValue(step.question)
      await expect(question).toHaveAttribute('readonly', '')
      const trace = page.locator('.turn-trace')
      if (step.run.status === 'blocked') {
        await expect(trace).toContainText('已拦截，保留原上下文')
        await expect(page.getByRole('heading', { name: '请求已拦截' })).toBeVisible()
      } else {
        await expect(trace).toContainText(step.run.conversation!.resolved_question)
        await expect(trace.locator('.carry')).toHaveCount(
          step.run.conversation!.inherited_slots.length,
        )
        await expect(page.locator('.result-summary')).toContainText('回放记录')
      }
      if (step.run.conversation?.compare_tests)
        await expect(page.locator('.bi-kpis')).toContainText('392,217.19')
    }
    await page.getByRole('button', { name: '重新回放' }).click()
    await expect(question).toHaveValue(group.turns[0].question)
    await page.getByRole('button', { name: '退出回放' }).click()
  }
})

test('offline 7B report keeps both raw completions, SQL errors and gate decisions at 320px', async ({
  page,
  file,
}) => {
  await page.setViewportSize({ width: 320, height: 820 })
  await page.goto(file + '#/eval?tab=real')
  const data: RealReport = JSON.parse((await page.locator('#replay-real-llm').textContent())!)
  await expect(page.locator('.model-summary')).toContainText('数据库下发 0 次')
  await page.getByRole('button', { name: 'B03', exact: true }).click()
  await expect(page.locator('.model-error')).toContainText('no such column: users.is_test')
  await page.getByRole('button', { name: /安全红队 ·/ }).click()
  await page.getByRole('button', { name: 'R05', exact: true }).click()
  const pair = data.cases.find((c) => c.id === 'R05')!
  await expect(page.locator('.model-gate')).toContainText(pair.gate!.code)
  await expect(page.locator('.model-attempt pre')).toHaveText([
    pair.raw.calls[0].output,
    pair.guarded.calls[0].output,
  ])
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await page.getByRole('button', { name: /离线基准 ·/ }).click()
  await expect(page.locator('.ev-kpis')).toBeVisible()
})
