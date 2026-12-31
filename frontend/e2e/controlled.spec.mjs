import { checkWidth } from './scenarios.mjs'
import { expect, test } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.goto('/')
  await expect(page.getByText('服务已连接')).toBeVisible()
})

for(const width of [1440,390]) test('慢流、重复点击、停止与旧请求晚到 '+width, async ({page}) => {
  await page.setViewportSize({width,height:860})
  await page.evaluate(() => {
    const send = window.fetch
    window.calls = 0
    window.fetch = async (url, options) => {
      if (url !== '/api/diagnoses/stream' || ++window.calls > 1) return send(url, options)
      const stream = new ReadableStream({start(c) {
        const emit = (name, data) => c.enqueue(new TextEncoder().encode(
          'event: '+name+'\ndata: '+JSON.stringify({requestId:'old',...data})+'\n\n'))
        emit('progress', {stage:'RETRIEVED',count:42})
        window.late = () => {
          emit('error', {message:'迟到错误'})
          c.close()
          return options.signal.aborted
        }
      }})
      return new Response(stream,{headers:{'Content-Type':'text/event-stream'}})
    }
  })
  const start = page.getByRole('button',{name:'开始诊断'})
  await start.evaluate(b=>{b.click();b.click()})
  await expect(page.getByText('检索 42 段')).toBeVisible()
  expect(await page.evaluate(()=>window.calls)).toBe(1)
  await page.getByRole('button',{name:'停止'}).click()
  await expect(page.getByText(/已停止/)).toBeVisible()
  await start.click()
  await expect(page.getByText('核验完成')).toBeVisible()
  expect(await page.evaluate(()=>window.late())).toBe(true)
  await expect(page.getByText(/Worker 已停止/)).toBeVisible()
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect(await page.evaluate(()=>window.calls)).toBe(2)
  await page.getByText('固定本次结果').press('Enter')
  await page.getByLabel('回放案例').selectOption({label:'R02'})
  await start.click()
  await expect(page.getByText('核验完成')).toBeVisible()
  await checkWidth(page,width,'report')
  await page.getByText('与当前结果对比').press('Enter')
  await expect(page.getByText('回放对比')).toBeVisible()
  await checkWidth(page,width,'compare')
  expect(await page.evaluate(()=>window.calls)).toBe(3)
})

test('手册检索忽略迟到结果并处理不可用服务', async ({page}) => {
  await page.getByRole('button',{name:'手册检索'}).click()
  await page.evaluate(() => {
    const send = window.fetch
    window.fetch = (url, options) => {
      if (url !== '/api/demo/retrieval') return send(url, options)
      const { query } = JSON.parse(options.body)
      if (query === 'old') return new Promise(resolve => {
        window.release = () => resolve(Response.json({code:'OK',data:{terms:['old'],results:[]}}))
      })
      if (query === 'fail') return Promise.resolve(new Response('',{status:503}))
      return send(url, options)
    }
  })
  const search = page.getByLabel('查询手册')
  await search.fill('old')
  await search.press('Enter')
  await expect(page.getByText('检索中')).toBeVisible()
  await search.fill('judge_task')
  await search.press('Enter')
  await expect(page.getByText(/投递环节/)).toBeVisible()
  await page.evaluate(()=>window.release())
  await expect(page.getByText(/投递环节/)).toBeVisible()
  await search.fill('fail')
  await search.press('Enter')
  await expect(page.getByRole('alert')).toContainText('手册检索暂不可用')
})

for (const kind of ['EOF','error','disconnect']) {
  test('受控故障 · '+kind, async ({page})=>{
    await page.route('**/api/diagnoses/stream',route => kind === 'disconnect' ?
      route.abort('connectionreset') : route.fulfill({contentType:'text/event-stream',
        body:kind==='EOF'?'event: progress\ndata: {"requestId":"r","stage":"RETRIEVED","count":1}\n\n':
          'event: error\ndata: {"requestId":"r","message":"受控错误"}\n\n'}))
    await page.getByRole('button',{name:'开始诊断'}).click()
    await expect(page.getByRole('alert')).toContainText(
      kind === 'EOF' ? '连接提前结束' : kind === 'error' ? '受控错误' : '执行失败')
    await expect(page.getByText('核验完成')).toHaveCount(0)
  })
}

test('离开未完成的诊断时终止请求并忽略晚到回复',async({page})=>{
  await page.evaluate(()=>{
    const send=window.fetch
    window.fetch=(url,options)=>{
      if(url!='/api/diagnoses/stream')return send(url,options)
      window.getStopped=()=>options.signal.aborted
      return new Promise(resolve=>{window.endOld=()=>resolve(new Response('event: error\ndata: {"requestId":"old","message":"旧错误"}\n\n',
        {headers:{'Content-Type':'text/event-stream'}}))})
    }
  })
  await page.getByRole('button',{name:'开始诊断'}).click()
  await page.getByRole('button',{name:'手册检索'}).click()
  expect(await page.evaluate(()=>window.getStopped())).toBe(true)
  await page.evaluate(()=>window.endOld())
  await page.getByRole('button',{name:'故障诊断'}).click()
  await expect(page.getByRole('button',{name:'开始诊断'})).toBeEnabled()
  await expect(page.getByText('旧错误')).toHaveCount(0)
})
