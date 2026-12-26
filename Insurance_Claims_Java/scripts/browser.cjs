// Opt-in, isolated local check. Never point the runner at an existing demo session.
const {chromium} = require('playwright');
const {execFileSync} = require('node:child_process');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '..');
const cmd = path.join(root, 'demo-java');
const customer = 'http://127.0.0.1:8002';
const adjuster = 'http://127.0.0.1:8001';
const approve = process.argv.includes('--approve-synthetic-once');
const reviewOnly = process.argv.includes('--review-only');
assert.ok(!(approve && reviewOnly), 'Review-only runs cannot submit decisions');
fs.mkdirSync(path.join(root, ".local"), {recursive:true,mode:0o700});
const run = fs.mkdtempSync(path.join(root, '.local/browser-'));
const env = {...process.env, CLAIMS_TEST_RUN: path.basename(run)};
function local(action) {
  execFileSync(cmd, [action], {env, stdio: 'inherit'});
}
function response(page, suffix, method='POST') {
  return page.waitForResponse(r => r.url().endsWith(suffix) && r.request().method() === method);
}
async function scenario(browser) {
  const a = await browser.newPage();
  const c = await browser.newPage();
  for (const page of [a,c]) {
    await page.route('**/*', route => [customer,adjuster].includes(new URL(route.request().url()).origin)
      ? route.continue() : route.abort());
    page.on('dialog', d => d.accept());
    page.setDefaultTimeout(15000);
  }
  await a.goto(adjuster);
  await a.click('#signIn');
  await a.waitForURL('**/queue.html');
  await a.goto(adjuster+'/policies.html');
  for (const [key, value] of Object.entries({
    policyholderName:'Test Driver', vin:'DEMO-1', listedDrivers:'Test Driver', limits:'5000',
    deductible:'500', effectiveDate:'2026-01-01', expirationDate:'2026-12-31'
  })) await a.fill('#'+key,value);
  const created = response(a,'/api/policies');
  await a.click('#createBtn');
  const policy = (await (await created).json()).policy_number;
  assert.match(policy, /^POL-[A-Z0-9]+$/);
  console.log('Policy created in isolated storage');
  await c.goto(customer);
  await c.click('#clientSignIn');
  await c.click('#startBtn');
  await c.waitForURL('**/chat.html');
  async function send(text) {
    await c.fill('#textInput',text);
    const message = response(c,'/message');
    await c.click('#sendBtn');
    const res = await message;
    assert.equal(res.status(),200);
    return res.json();
  }
  const first = await send('My policy is '+policy+'. I had a collision.');
  assert.ok(!first.outcome && !first.rate_limited);
  if (reviewOnly) {
    const oversized = await c.evaluate(async () => {
      const data = new FormData();
      const bytes = new Uint8Array(10 * 1024 * 1024 + 1);
      data.append('images', new Blob([bytes], {type:'image/png'}), 'oversized.png');
      const id = localStorage.getItem('claims_session_id');
      const res = await fetch('/api/session/'+id+'/message', {method:'POST', body:data});
      return {status:res.status, detail:(await res.json()).detail};
    });
    assert.deepEqual(oversized, {status:413, detail:'Photo exceeds the 10 MB limit'});
    console.log('Oversized browser upload returned 413 with JSON detail');
  }
  local('restart-runtime');
  await c.reload();
  await c.setInputFiles('#photoInput',[0,1,2].map(i => path.resolve(root,
    '../Insurance_Claims/data/seed/photos/CLM-93776584/'+i+'.webp')));
  const result = await send('VIN DEMO-1. Test Driver at Junction on 2026-09-03. Front impact with suspension noise. Not drivable, no injuries, no other party, no police report.');
  assert.equal(result.outcome?.status,'pending_review');
  await c.waitForSelector('#refreshDecision');
  const id = result.claim_id;
  assert.match(id,/^CLM-[A-Z0-9]+$/);
  console.log('Restart, upload and pending review passed');
  await a.goto(adjuster+'/queue.html');
  await a.click('a[href="claim.html?id='+id+'"]');
  await a.waitForSelector('#btnApprove');
  await a.waitForFunction(() => [...document.images].filter(i=>i.naturalWidth>0).length>=3);
  if (reviewOnly) {
    const queue = await (await a.request.get(adjuster+'/api/queue')).json();
    assert.deepEqual(queue.map(row => row.claim_id), [id]);
    assert.deepEqual(await (await a.request.get(adjuster+'/api/history')).json(), []);
    console.log('Three photos, one pending review and empty decision history verified');
    return;
  }
  const decision = '/api/claims/'+id+'/decision';
  const reject = await a.request.post(adjuster+decision, {headers:{Origin:adjuster},
    data:{action:'approve',amount:5001,reason:'Synthetic over-limit rejection test'}});
  assert.equal(reject.status(),400);
  console.log('Three photos loaded and over-limit request rejected');
  if (!approve) return;
  await a.click('#btnApprove');
  await a.fill('#amount','4859');
  await a.fill('#reason','Automated local synthetic approval');
  await a.click('#submitBtn');
  const posted = response(a,decision);
  await a.click('#confirmModal');
  assert.ok((await posted).ok());
  await a.waitForURL('**/history.html');
  await a.waitForSelector('a[href="claim.html?id='+id+'"]');
  const queue = await (await a.request.get(adjuster+'/api/queue')).json();
  assert.equal(queue.length,0);
  await c.click('#refreshDecision');
  await c.waitForSelector('#outcome .approved');
  assert.match(await c.innerText('#outcome'),/4,859/);
  assert.ok(!(await c.innerText('body')).includes('Automated local synthetic approval'));
  console.log('One automated approval, history, empty queue and customer refresh passed');
}
(async () => {
  console.log('Private evidence directory .local/'+path.basename(run));
  local('start');
  try {
    const browser = await chromium.launch({channel:'chrome', headless:true});
    try { await scenario(browser); } finally { await browser.close(); }
  } finally { local('stop'); }
})().catch(error => {console.error(error);process.exitCode=1;});
