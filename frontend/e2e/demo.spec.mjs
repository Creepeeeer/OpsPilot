import {checkCases} from './scenarios.mjs'
import { expect, test } from '@playwright/test'

const button = (page, name) => page.getByRole('button', {name, exact:true})
const select = (page, value) => page.getByLabel('回放案例').selectOption({label:value})
const run = async page => {
  await button(page, '开始诊断').click()
  await expect(page.getByText('核验完成')).toBeVisible()
}

test.beforeEach(async ({page, request}) => {
  const demo = await request.get('/api/demo')
  expect((await demo.json()).data).toMatchObject({mode:'REPLAY', model:'OFFLINE_STUB', logWindows:[5]})
  await page.goto('/')
  await expect(page.getByText('服务已连接')).toBeVisible()
  await expect(page.getByRole('button',{name:'导入文档'})).toHaveCount(0)
})

test('真实回放 · 请求隔离、固定、手册与三例对比', async ({ page }) => {
  const traces = []
  page.on('request', r => { if(r.url().includes('/api/traces/')) traces.push(r.url()) })
  const posts = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/api/diagnoses'))
      posts.push([new URL(r.url()).pathname, r.postDataJSON().caseId])
  })
  const question = page.getByLabel('故障描述')
  const original = await question.inputValue()
  await question.press('Control+Enter')
  const evidence = page.locator('aside')
  for (const [id, value] of [['T1','ready=36'],['T2','worker=STOPPED']]) {
    const block = evidence.locator('details').filter({hasText:id})
    await block.locator('summary').click()
    await expect(block.getByText(value, {exact:false})).toBeVisible()
    await expect(block.getByText(/来源采样/)).toBeVisible()
  }
  const meter=page.locator('details.meter')
  await meter.locator('summary').click()
  await expect(meter).toContainText('chat · 3 次')
  await expect(meter).toContainText('tool · 2 次')
  await expect(meter).toContainText('费用 未知')
  await meter.locator('summary').click()
  await expect(meter).not.toHaveAttribute('open','')
  expect(traces).toEqual([])
  await button(page,'固定本次结果').click()
  await button(page,'手册检索').click()
  const search = page.getByLabel('查询手册')
  for (const [q, match] of [['judge_task judge_task','投递环节'], ['消费者为零','消费环节'],
                            ['卡了半天谁来收回任务','投递环节'], ['zznone999','未找到匹配章节']]) {
    await search.fill(q)
    await search.press('Enter')
    await expect(page.getByText(match,{exact:false}).first()).toBeVisible()
    if (q.startsWith('judge')) {
      await page.getByText(/分数明细/).click()
      await expect(page.getByRole('cell',{name:'judge_task',exact:true})).toBeVisible()
    }
  }
  await button(page,'故障诊断').click()
  await expect(button(page,'已固定 R01')).toBeVisible()
  await expect(evidence.getByText(/ready=36/)).toBeVisible()
  await select(page,'R02')
  await expect(question).toHaveValue(original)
  await run(page)
  await button(page,'与当前结果对比').click()
  const row = page.locator('.tool-row').filter({hasText:'getQueueStatus'})
  await expect(row.locator('.pair > div').first()).toContainText(/R01 \/ T1.*ready=36/s)
  await expect(row.locator('.pair > div').last()).toContainText(/R02 \/ T1.*ready=0/s)
  await button(page,'关闭对比').click()
  expect(posts).toHaveLength(2)
  await select(page,'R03')
  await run(page)
  await expect(page.getByText('队列状态未知。')).toBeVisible()
  await expect(evidence).not.toContainText('consumers=0')
  await button(page,'重置').click()
  await expect(page.getByText(/已固定/)).toHaveCount(0)
  expect(posts).toEqual(['R01','R02','R03'].map(id=>['/api/diagnoses/stream',id]))
  console.log('真实核心流程', posts)
})

test('窄屏 · 日志窗口、长标识与键盘操作', async ({page}) => {
  await page.setViewportSize({width:375,height:812})
  await select(page,'R02')
  await page.getByLabel('观测窗口').selectOption({label:'1 分钟'})
  await expect(page.getByText(/样例日志仅提供/)).toBeVisible()
  await page.getByLabel('故障描述').fill('排队' + 'task_'.repeat(100))
  await run(page)
  const summary = page.locator('aside summary').filter({hasText:'T3'})
  await summary.focus()
  await expect(summary).toBeFocused()
  await summary.press('Enter')
  await expect(page.getByText('时间未知')).toBeVisible()
  await expect(summary).toContainText('UNAVAILABLE')
  await button(page,'固定本次结果').click()
  await page.getByLabel('观测窗口').selectOption({label:'5 分钟'})
  await run(page)
  await button(page,'与当前结果对比').click()
  await expect(page.getByText(/问题或观测窗口不同/)).toBeVisible()
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('演示模式公开案例与实际请求',async({page})=>checkCases(page))
