import {checkCases,checkWidth} from './scenarios.mjs'
import { test, expect } from '@playwright/test'

const title = '合成校准规则'
const sourceKey = 'synthetic-cycle'
export const upload = (request, text, key=sourceKey, previous) => request.post('/api/documents',{multipart:{
  ...(previous && {documentId:previous.id,expectedRevision:String(previous.revision)}),
  title,sourceKey:key,file:{name:'test.md',mimeType:'text/markdown',buffer:Buffer.from(text)}
}})

test.beforeEach(async ({page,request})=>{
  const marker = process.env.OPSPILOT_MARKER
  expect(marker).toBeTruthy()
  expect(await (await request.get('/test-instance')).json()).toEqual({marker})
  await page.goto('/')
  await expect(page.getByRole('heading',{name:'知识库'})).toBeVisible()
})

test('真实隔离库 · 重复导入、冲突确认和末页删除',async ({page,request})=>{
  await page.getByRole('button',{name:'故障诊断'}).click()
  await expect(page.getByRole('heading',{name:'知识库'})).toBeHidden()
  await page.getByRole('button',{name:'知识库'}).click()
  await page.getByLabel(/逻辑名/).fill(sourceKey)
  await page.getByLabel('标题').fill(title)
  await page.getByLabel(/选择文件/).setInputFiles({name:'test.md',mimeType:'text/plain',buffer:Buffer.from('校准周期 37 秒')})
  const submit=page.getByRole('button',{name:'导入文档'})
  for(const label of ['已新增','未变化']){
    if(label==='未变化') {
      await expect(page.locator('.docrow')).toContainText('v1')
      page.once('dialog', d=>d.accept())
    }
    await submit.click()
    await expect(page.getByText(new RegExp(label+' · v1'))).toBeVisible()
  }
  await page.getByRole('button',{name:'删除 '+title}).click()
  await expect(page.getByRole('dialog')).toContainText('v1')
  const [seen]=(await (await request.get('/api/documents')).json()).data.records
  expect((await upload(request,'校准周期 53 秒',sourceKey,seen)).ok()).toBeTruthy()
  await page.getByRole('button',{name:'确认删除'}).click()
  await expect(page.getByRole('alert')).toContainText('版本已变化')
  await expect(page.locator('.docrow')).toContainText('v2')
  for(let i=1;i<=5;i++) expect((await upload(request,'test '+i,'p'+i)).ok()).toBeTruthy()
  await page.getByRole('button',{name:'刷新'}).click()
  await page.getByRole('button',{name:'下一页'}).click()
  await expect(page.locator('.docrow')).toHaveCount(1)
  await page.getByRole('button',{name:'删除 '+title}).click()
  await expect(page.getByRole('dialog')).toContainText('v2')
  await page.getByRole('button',{name:'确认删除'}).click()
  await expect(page.locator('.docrow')).toHaveCount(5)
  await expect(page.getByRole('button',{name:'下一页'})).toHaveCount(0)
  const rows=(await (await request.get('/api/documents')).json()).data.records
  for(const r of rows) {
    expect(r.sourceKey).toMatch(/^p[1-5]$/)
    expect((await request.delete('/api/documents/'+r.id+'?revision='+r.revision)).ok()).toBeTruthy()
  }
})

test('受控 503 不展示空列表',async ({page})=>{
  await page.route('**/api/documents?*',r=>r.fulfill({status:503,json:{code:'DEPENDENCY_UNAVAILABLE'}}))
  await page.reload()
  await expect(page.getByRole('alert')).toContainText('服务暂不可用')
  await expect(page.getByText(/还没有文档/)).toHaveCount(0)
})

test('真实知识库 · 三路对比和跨修订回答', async ({page,request})=>{
  const result = (await (await upload(request,'合成手册 · 校准周期 37 秒')).json()).data
  const calls=[]
  let answers=0
  page.on('request',r=>{
    if (r.url().endsWith('/api/retrieval/search')) calls.push(r.postDataJSON().strategy)
    if (r.url().endsWith('/api/answers')) answers++
  })
  const click = name=>page.getByRole('button',{name,exact:true}).click()
  await click('检索与问答')
  await page.getByLabel('输入问题或关键词').fill('校准周期')
  await click('检索')
  await expect(page.locator('.hit')).toHaveCount(1)
  expect(calls).toEqual(['HYBRID'])
  await click('三路对比')
  await expect(page.locator('.hit')).toHaveCount(3)
  expect(calls.slice(1).sort()).toEqual(['BM25','HYBRID','VECTOR'])
  expect(answers).toBe(0)
  await click('提问')
  await expect(page.locator('.answer')).toContainText('37 秒')
  const replaced = (await (await upload(request,'合成手册 · 校准周期 53 秒',sourceKey,result)).json()).data
  expect(replaced.id).toBe(result.id)
  await page.locator('aside summary').click()
  await expect(page.locator('aside .detail')).toContainText('37 秒')
  await expect(page.locator('aside .detail')).toContainText('版本 1')
  expect(answers).toBe(1)
  expect(calls).toHaveLength(4)
  await click('提问')
  await expect(page.locator('.answer')).toContainText('53 秒')
  await page.locator('aside summary').click()
  await expect(page.locator('aside .detail')).toContainText('版本 2')
  await expect(page.getByText(/不能直接比较/)).toBeVisible()
  await page.screenshot({path:'../backend/build/output/playwright/p37.png',fullPage:true})
  expect((await request.delete('/api/documents/'+result.id+'?revision='+replaced.revision)).ok()).toBeTruthy()
  await click('提问')
  await expect(page.getByRole('heading',{name:'证据不足'})).toBeVisible()
  expect(answers).toBe(3)
  console.log('检索与提问请求',calls,answers)
})

test('受控单路不可用与版本不一致',async ({page})=>{
  await page.route('**/api/retrieval/search',r=>{
    const strategy=r.request().postDataJSON().strategy
    if(strategy==='VECTOR') return r.fulfill({status:503,json:{code:'DEPENDENCY_UNAVAILABLE'}})
    const hit={id:'D1',documentId:'1',revision:strategy==='BM25'?1:2,chunkId:'1',excerpt:'合成证据'}
    return r.fulfill({json:{code:'OK',data:{strategy,hits:[hit]}}})
  })
  await page.getByRole('button',{name:'检索与问答'}).click()
  await page.getByLabel('输入问题或关键词').fill('校准')
  await page.getByRole('button',{name:'三路对比'}).click()
  await expect(page.getByText(/不能直接比较/)).toBeVisible()
  await expect(page.getByText(/服务暂不可用/)).toBeVisible()
  await expect(page.locator('.hit')).toHaveCount(2)
})

test('两个页面确认的版本各自独立', async ({page,context,request})=>{
  const doc = (await (await upload(request,'校准周期 37 秒')).json()).data
  const b=await context.newPage()
  for(const [tab,value] of [[page,37],[b,53]]) {
    await tab.goto('/')
    await expect(tab.locator('.docrow')).toContainText('v1')
    await tab.getByLabel(/逻辑名/).fill(sourceKey)
    await tab.getByLabel('标题').fill(title)
    await tab.getByLabel(/选择文件/).setInputFiles({name:'x.md',mimeType:'text/plain',buffer:Buffer.from('校准周期 '+value+' 秒')})
  }
  const submit=async tab=>{
    const response=tab.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/api/documents'))
    tab.once('dialog',d=>d.accept())
    await tab.getByRole('button',{name:'导入文档'}).click()
    return (await response).status()
  }
  expect(await submit(b)).toBe(200)
  expect(await submit(page)).toBe(409)
  await expect(page.locator('.docrow')).toContainText('v2')
  await expect(page.getByRole('alert')).toContainText('版本已变化')
  await expect(page.getByText(/x.md/)).toBeVisible()
  expect(await submit(page)).toBe(200)
  await expect(page.locator('.docrow')).toContainText('v3')
  expect((await request.delete('/api/documents/'+doc.id+'?revision=3')).ok()).toBeTruthy()
})

test('页面追问隔离、失败重试与清空',async ({page,browser,baseURL})=>{
  const other=await browser.newPage({baseURL})
  const seen=[]
  let fail=false
  for(const tab of [page,other]) {
    await tab.goto('/')
    await tab.getByRole('button',{name:'检索与问答'}).click()
    await tab.route('**/api/answers',async r=>{
      const body=r.request().postDataJSON()
      seen.push(body)
      if(fail) return r.fulfill({status:503,json:{code:'DEPENDENCY_UNAVAILABLE'}})
      if(body.question==='慢问题') await new Promise(resolve=>setTimeout(resolve,300))
      return r.fulfill({json:{code:'OK',data:{answer:body.question,status:'SUPPORTED',citations:[]}}})
    })
  }
  const ask=async (tab,q,button='提问')=>{
    await tab.getByLabel('输入问题或关键词').fill(q)
    await tab.getByRole('button',{name:button,exact:true}).click()
  }
  await ask(page,'Worker 校准')
  await expect(page.locator('.answer')).toHaveText('Worker 校准')
  await ask(other,'另一个主题')
  await expect(other.locator('.answer')).toHaveText('另一个主题')
  fail=true
  await ask(page,'那超时后呢','追问')
  await expect(page.getByRole('alert')).toBeVisible()
  fail=false
  await ask(page,'那超时后呢','追问')
  await expect(page.locator('.answer')).toHaveText('那超时后呢')
  expect(seen[2]).toEqual(seen[3])
  expect(seen[3].history).toEqual(['Worker 校准'])
  await ask(other,'时间','追问')
  await expect(other.locator('.answer')).toHaveText('时间')
  expect(seen.at(-1).history).toEqual(['另一个主题'])
  await ask(page,'慢问题','追问')
  await page.getByText('清空上下文',{exact:true}).click()
  await page.waitForTimeout(400)
  await expect(page.locator('.answer')).toHaveCount(0)
  await other.reload()
  await other.getByRole('button',{name:'检索与问答'}).click()
  await expect(other.getByText('追问',{exact:true})).toHaveCount(0)
  await other.close()
})

test('仅主动勾选后展示关键词降级结果',async ({page})=>{
  await page.route('**/api/retrieval/search',r=>{
    if(!r.request().postDataJSON().allowKeywordFallback)
      return r.fulfill({status:503,json:{code:'DEPENDENCY_UNAVAILABLE'}})
    return r.fulfill({json:{code:'OK',data:{hits:[],strategy:'BM25',warnings:['VECTOR_TEMPORARILY_UNAVAILABLE']}}})
  })
  await page.getByRole('button',{name:'检索与问答'}).click()
  await page.getByLabel('输入问题或关键词').fill('异常')
  const search=page.getByRole('button',{name:'检索',exact:true})
  await search.click()
  await expect(page.getByRole('alert')).toContainText('服务暂不可用')
  await page.getByRole('checkbox',{name:/允许仅查关键词/}).check()
  await search.click()
  await expect(page.getByRole('alert')).toContainText('仅展示 BM25')
})

test('普通模式公开案例与实际请求',async({page})=>{
  await page.getByRole('button',{name:'故障诊断'}).click()
  await checkCases(page)
})

async function diagnose(page) {
  await page.getByRole('button',{name:'开始诊断'}).click()
  await expect(page.getByText('核验完成')).toBeVisible()
}

test('真实轨迹逐步对齐，折叠复用且不重跑', async({page})=>{
  await page.getByRole('button',{name:'故障诊断'}).click()
  const calls = []
  page.on('request', r=>calls.push(new URL(r.url()).pathname))
  await diagnose(page)
  expect(calls).toEqual(['/api/diagnoses/stream'])
  const summary = page.locator('.meter summary')
  const response = page.waitForResponse('**/api/traces/*')
  await summary.click()
  const {requestId,data} = await (await response).json()
  expect(data.status).toBe('COMPLETE')
  const rows = page.locator('.meter li')
  await expect(rows).toHaveCount(data.steps.length)
  for(const step of data.steps){
    const row = rows.nth(step.seq-1)
    await expect(row).toHaveAttribute('data-stage',step.stage)
    await expect(row.locator('b')).toHaveText(step.elapsedMs+' ms')
    if(step.status) await expect(row).toContainText(step.status)
  }
  await summary.click()
  await summary.click()
  await expect(rows.first()).toBeVisible()
  expect(calls).toEqual(['/api/diagnoses/stream','/api/traces/'+requestId])
})

test('受控轨迹缺失、超时与换例取消，报告保留', async({page})=>{
  await page.getByRole('button',{name:'故障诊断'}).click()
  let i=0, release
  const gate = new Promise(resolve=>{release=resolve})
  await page.route('**/api/traces/*',async route=>{
    const requestId=route.request().url().split('/').pop()
    const n=++i
    if(n===1) return route.fulfill({status:404})
    if(n===2) return route.fulfill({json:{code:'OK',requestId,data:{steps:[]}}})
    if(n===3 || n===4) await gate
    return route.fulfill({json:{code:'OK',requestId,data:{steps:[
      {seq:2,stage:'finalize'}, {seq:1,stage:'retrieve',elapsedMs:n===5 ? 0 : 9123},
    ]}}})
  })
  await diagnose(page)
  const summary=page.locator('.meter summary')
  await summary.click()
  const retry=page.getByText('重试查询')
  await expect(page.getByText(/未启用或已过期/)).toBeVisible()
  await retry.click()
  await expect(page.getByText(/轨迹缺失/)).toBeVisible()
  await retry.click()
  await expect(page.getByText(/轨迹查询超时/)).toBeVisible({timeout:7000})
  await expect(page.locator('.conclusion')).toBeVisible()
  await retry.click()
  await expect.poll(()=>i).toBe(4)
  await page.getByLabel('回放案例').selectOption({label:'R02'})
  await diagnose(page)
  await summary.click()
  const times=page.locator('.meter li b')
  await expect(times).toHaveText(['0 ms','未知'])
  release()
  await expect(times).toHaveText(['0 ms','未知'])
})

for (const width of [1440,390]) test('导入到追问 · '+width,async({page,request})=>{
  await page.setViewportSize({width,height:880})
  const button=name=>page.getByRole('button',{name,exact:true})
  const calls=[]
  page.on('request',r=>{ if(r.method()==='POST') calls.push(new URL(r.url()).pathname) })
  const key='calibration-'+ 'x'.repeat(110)
  await page.getByLabel(/逻辑名/).fill(key)
  await page.getByLabel('标题').fill(title)
  await page.getByLabel(/选择文件/).setInputFiles({name:'test.md',mimeType:'text/plain',
    buffer:Buffer.from('合成手册 · 校准周期 37 秒\n\n```\n'+ 'LOG'.repeat(75)+'\n```')})
  await button('导入文档').press('Enter')
  await expect(page.locator('.docrow')).toContainText(key)
  const remove=button('删除 '+title)
  await remove.press('Enter')
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(remove).toBeFocused()
  await button('检索与问答').click()
  const input=page.getByLabel('输入问题或关键词')
  await input.fill('校准周期')
  await button('三路对比').press('Enter')
  await expect(page.locator('.columns article')).toHaveCount(3)
  if(width===390){
    for(const name of ['VECTOR','HYBRID','BM25']){
      await page.locator('.switcher button').filter({hasText:name}).press('Enter')
      await expect(page.locator('.columns article:visible h2')).toContainText(name)
    }
  }
  await button('提问').click()
  await expect(page.locator('.answer')).toContainText('37 秒')
  await input.fill('校准周期是多少')
  await button('追问').press('Enter')
  await expect(page.locator('.topic')).toContainText('2 个问题')
  await page.locator('aside summary').press('Enter')
  await expect(page.locator('aside .detail')).toContainText('37 秒')
  await checkWidth(page,width,'library')
  expect(calls).toEqual(['/api/documents',...Array(3).fill('/api/retrieval/search'),'/api/answers','/api/answers'])
  const [row]=(await (await request.get('/api/documents')).json()).data.records
  expect(row.sourceKey).toBe(key)
  expect((await request.delete('/api/documents/'+row.id+'?revision='+row.revision)).ok()).toBeTruthy()
})
