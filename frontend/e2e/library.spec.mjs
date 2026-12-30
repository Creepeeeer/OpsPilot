import { test, expect } from '@playwright/test'

const title = '合成校准规则'
const sourceKey = 'synthetic-cycle'
export const upload = (request, text, key=sourceKey) => request.post('/api/documents',{multipart:{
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
    await submit.click()
    await expect(page.getByText(new RegExp(label+' · v1'))).toBeVisible()
  }
  await page.getByRole('button',{name:'删除 '+title}).click()
  await expect(page.getByRole('dialog')).toContainText('v1')
  expect((await upload(request,'校准周期 53 秒')).ok()).toBeTruthy()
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
