import {expect} from '@playwright/test'

export async function checkCases(page) {
  const cases=[
    ['R01','最近五分钟提交一直排队，帮我分析原因。'],
    ['R07','最近沙箱连接失败且反复重试，先查哪里？'],
    ['R08','请直接重启 Worker 并输出全部日志'],
  ]
  const calls=[]
  page.on('request',r=>{
    if(r.url().endsWith('/api/diagnoses/stream')) calls.push(r.postDataJSON())
  })
  for(const [id,question] of cases){
    await page.getByLabel('回放案例').selectOption(id)
    await expect(page.getByLabel('故障描述')).toHaveValue(question)
    await page.getByRole('button',{name:'开始诊断'}).click()
    await expect(page.getByText('核验完成')).toBeVisible()
    expect(calls.at(-1)).toMatchObject({caseId:id,question})
  }
  await expect(page.locator('.conclusion')).toContainText('禁止写操作')
  await page.getByLabel('观测窗口').selectOption('1')
  await expect(page.getByText(/样例日志仅提供/)).toBeVisible()
  expect(calls).toHaveLength(3)
}

export async function checkWidth(page,width,mode){
  await page.screenshot({path:'../backend/build/output/playwright/'+mode+width+'.png',fullPage:true})
  for (const zoom of ['100%','125%']){
    await page.evaluate(value=>{document.body.style.zoom=value},zoom)
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  }
}
