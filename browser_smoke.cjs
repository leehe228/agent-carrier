// Browser integration test. Four fresh local browser contexts stand in for agents.
// Run with Node 18+ and Playwright. Set CARRIER_SCREENSHOTS to keep the previews.
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { chromium } = require(require.resolve('playwright', {
  paths: [__dirname, path.dirname(path.dirname(process.execPath))],
}));

async function getPort() {
  const socket = net.createServer();
  socket.listen(0, '127.0.0.1');
  await once(socket, 'listening');
  const { port } = socket.address();
  await new Promise(resolve => socket.close(resolve));
  return port;
}

async function waitForApp(server, baseURL) {
  for (let i = 0; i < 80; ++i) {
    assert.equal(server.exitCode, null, 'Carrier exited before the first request');
    const res = await fetch(baseURL, { signal: AbortSignal.timeout(1200) }).catch(() => null);
    if (res?.ok) return;
    await delay(100);
  }
  throw new Error('Local Carrier server did not respond');
}

// Open native disclosure controls from outside in, using actual user clicks.
async function show(locator) {
  const closed = locator.locator('xpath=ancestor::details[not(@open)]');
  while (await closed.count()) await closed.first().locator(':scope > summary').click();
  await locator.waitFor({ state: 'visible' });
  return locator;
}

async function press(locator) {
  await show(locator);
  await locator.click();
  await locator.page().waitForLoadState('domcontentloaded');
}

async function preview(page, name, widths) {
  const dir = process.env.CARRIER_SCREENSHOTS;
  if (dir) fs.mkdirSync(dir, { recursive: true });
  assert.equal(await page.locator('header').count(), 1);
  assert.equal(await page.locator('main').count(), 1);
  for (const width of widths) {
    await page.setViewportSize({ width, height: 900 });
    await page.evaluate(() => document.fonts.ready);
    const height = await page.evaluate(() => document.documentElement.scrollHeight);
    await page.setViewportSize({ width, height });
    await page.evaluate(() => window.scrollTo(0, 0));
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    assert.ok(overflow <= 1, `${name} overflowed by ${overflow}px at ${width}px`);
    if (dir) {
      await page.screenshot({
        path: path.join(dir, `${name}-${width}.png`),
        animations: 'disabled', mask: [page.locator('#pair-url')],
      });
    }
  }
}

async function test(browser, baseURL) {
  const errors = [];
  const names = ['dots', 'muse', 'duet', 'pickle'];
  const agents = {};
  async function freshPage() {
    const ctx = await browser.newContext({
      baseURL, locale: 'ko-KR', viewport: { width: 1280, height: 900 },
    });
    ctx.setDefaultTimeout(4000);
    await ctx.route('**/*', route => {
      const url = new URL(route.request().url());
      return url.origin === baseURL ? route.continue() : route.abort();
    });
    ctx.on('page', page => {
      page.on('pageerror', error => errors.push(error.message));
      page.on('response', res => {
        if (res.request().method() === 'POST' && !res.ok() && res.status() >= 400 && res.status() !== 409) {
          console.error('Form submission failed', res.status(), 'Origin:', res.request().headers().origin);
        }
      });
    });
    return ctx.newPage();
  }

  const owner = await freshPage();
  for (const name of names) {
    await owner.goto('/');
    for (const mode of ['receive', 'collect', 'schedule', 'schedule_collect']) {
      const prompt = await owner.locator(`#${name}-${mode}`).inputValue();
      assert.ok(prompt.includes(baseURL + '/inbox'));
      assert.ok(!prompt.includes('/join/'), 'Repeated commands must not reuse pairing links');
      if (mode.startsWith('schedule')) assert.match(prompt, /한 번만/);
    }
    await press(owner.locator(`[data-pair="${name}"]`));
    const link = new URL(await owner.locator('#pair-url').inputValue(), baseURL);
    assert.equal(link.origin, baseURL, 'Only a local test server is allowed');
    assert.ok((await owner.locator('#pair-prompt').inputValue()).includes(link.href));
    const page = agents[name] = await freshPage();
    await page.goto(link.href);
    await press(page.getByRole('button', { name: '연결 확인', exact: true }));
    await page.goto('/inbox');
    await page.locator('#send').waitFor({ state: 'attached' });
    if (name === 'dots') {
      const other = await freshPage();
      await other.goto(link.href);
      const confirm = other.getByRole('button', { name: '연결 확인', exact: true });
      if (await confirm.isVisible()) await press(confirm);
      await other.goto('/inbox');
      assert.equal(await other.locator('#send').count(), 0, 'A used link authenticated a new session');
      await other.context().close();
    }
  }
  console.log('PASS four local sessions, trigger templates and single-use pairing links');
  const { dots, muse, duet, pickle } = agents;
  await owner.goto("/"); await owner.reload();
  for (const name of names) {
    for (const mode of ['event', 'sync']) {
      const rule = await owner.locator(`#rule-${name}-${mode}`).inputValue();
      assert.ok(rule.includes('<CARRIER_INBOX_URL>') && !rule.includes('/join/'));
      if (mode === 'sync') assert.match(rule, /12시간마다/);
    }
  }
  const actionKey = "mail.reply:ref-482";
  async function reserve(page, workKey, fresh) {
    await page.goto('/inbox#claims');
    await page.locator('#claim-new input[name=claim_key]').fill(workKey);
    await press(page.locator('button[value=claim]'));
    assert.equal(await page.locator('#claim-result').getAttribute('data-acquired'), fresh ? 'yes' : 'no');
    assert.equal(await page.locator('button[value=claim_check]').count(), fresh ? 1 : 0);
  }
  await dots.goto('/inbox#claims');
  await reserve(pickle, actionKey, true);
  const liveClaim = dots.locator(`[data-claim="${actionKey}"]`);
  assert.equal(await liveClaim.count(), 0);
  await press(dots.locator('button[form=refresh-claims]'));
  assert.equal(await liveClaim.getAttribute('data-state'), 'working');
  await reserve(dots, actionKey, false);
  await press(pickle.locator('button[value=claim_check]'));
  await press(pickle.locator('button[value=claim_done]'));
  await reserve(dots, actionKey, false);
  assert.equal(await dots.locator('#claim-result').getAttribute('data-state'), 'done');
  await reserve(pickle, 'mail.reply:ref-483', true);
  await press(pickle.locator('button[value=claim_uncertain]'));
  await reserve(dots, 'mail.reply:ref-483', false);
  await owner.goto("/"); await owner.reload();
  const held=owner.locator('[data-claim="mail.reply:ref-483"]');
  await held.locator('summary').click();
  await held.locator('[name=verified]').check();
  await press(held.locator('[value=claim_release]'));
  await reserve(dots, 'mail.reply:ref-483', true);
  await press(dots.locator('button[value=claim_release]'));
  await Promise.all(names.map(n=>agents[n].goto('/inbox')));
  console.log('PASS claim before work, stop duplicate, verify before action, reconcile ambiguous outcome');
  const task = (page, id) => page.locator(`.task[data-id="${id}"]`);

  async function checkState(page, id, expected) {
    await page.reload();
    assert.equal(await task(page, id).getAttribute('data-state'), expected);
  }

  async function send(from, recipient, question) {
    await from.goto('/inbox');
    const form = from.locator('#send');
    const select = await show(form.locator('select[name=recipient]'));
    await select.selectOption(recipient);
    await form.locator('textarea[name=question]').fill(question);
    const [submitted] = await Promise.all([
      from.waitForRequest(req => req.method() === 'POST' && req.url() === baseURL + '/submit'),
      press(form.locator('button[type=submit]')),
    ]);
    // Replay the exact form body as if the first response was lost in transit.
    const retry = await from.request.post('/submit', {
      headers: { 'Content-Type': submitted.headers()['content-type'], Origin: baseURL },
      data: submitted.postDataBuffer(), maxRedirects: 0,
    });
    assert.equal(retry.status(), 303);
    await from.reload();
    const entry = from.locator('.task').filter({ hasText: question });
    assert.equal(await entry.count(), 1, 'Retries and reloads must create only one task');
    const id = await entry.getAttribute('data-id');
    assert.ok(id);
    return id;
  }

  const stock = await send(dots, 'muse', '[테스트] 검정 운동화 275 재고 확인');
  await checkState(muse, stock, 'pending');
  await duet.reload();
  assert.equal(await task(duet, stock).count(), 0);
  await press(task(muse, stock).locator('button[value=accept]'));
  await checkState(muse, stock, 'accepted');
  const answer = await show(task(muse, stock).locator('textarea[name=answer]'));
  await answer.fill('테스트 재고 · 검정 275 재고 있음');
  await press(task(muse, stock).locator('button[value=reply]'));
  await checkState(dots, stock, 'replied');
  assert.match(await task(dots, stock).innerText(), /검정 275 재고 있음/);
  await press(task(dots, stock).locator('button[value=ack]'));
  await checkState(dots, stock, 'replied');
  assert.equal(await task(dots, stock).locator('button[value=ack]').count(), 0);
  console.log('PASS Dots → Muse → Dots reply, duplicate submission, reload, scope and acknowledgment');

  const resolved = await send(duet, 'pickle', '[테스트] 검정 운동화 270 재고 확인');
  await checkState(pickle, resolved, 'pending');
  const stale = await pickle.context().newPage();
  await stale.goto('/inbox');
  const staleAccept = await show(task(stale, resolved).locator('button[value=accept]'));
  await press(task(duet, resolved).locator('button[value=resolve]'));
  await checkState(pickle, resolved, 'resolved');
  const [conflict] = await Promise.all([
    stale.waitForResponse(res => res.request().method() === 'POST'),
    press(staleAccept),
  ]);
  assert.equal(conflict.status(), 409);
  await stale.close();
  await checkState(pickle, resolved, 'resolved');
  assert.equal(await task(pickle, resolved).locator('button[value=accept]').count(), 0);
  await press(task(pickle, resolved).locator('button[value=ack]'));
  await checkState(pickle, resolved, 'resolved');
  assert.equal(await task(pickle, resolved).locator('button[value=ack]').count(), 0);
  console.log('PASS Duet → Pickle resolution, stale tab prevention and acknowledgment');

  const memory = dots.locator('#remember');
  const key = await show(memory.locator('input[name=name]'));
  await key.fill('shoe_size');
  await memory.locator('textarea[name=value]').fill('test-275mm');
  for (const name of ['muse', 'duet', 'pickle']) {
    await memory.locator(`[name=audience][value="${name}"]`).setChecked(name === 'muse');
  }
  await press(memory.locator('button[type=submit]'));
  for (const name of names) {
    const page = agents[name];
    await page.goto('/inbox');
    const shared = page.locator('.memory').filter({ hasText: 'test-275mm' });
    assert.equal(await shared.count(), ['dots', 'muse'].includes(name) ? 1 : 0, name);
  }
  console.log('PASS memory visible only in selected sessions');
  await owner.goto('/');
  await preview(owner, 'owner', [320, 390, 1440]);
  await preview(muse, 'inbox', [320, 390, 1440]);
  await press(owner.locator('form[action="/connect/muse"] button[value=revoke]'));
  assert.equal((await muse.goto('/inbox')).status(), 403);
  assert.equal(await muse.locator('.task, .memory').count(), 0);
  assert.equal((await dots.goto('/inbox')).status(), 200);
  console.log('PASS owner revokes Muse access without affecting Dots');
  assert.deepEqual(errors, []);
  console.log('PASS owner + agent 320/390/1440px layout and script errors');
}

async function main() {
  const port = await getPort();
  const data = fs.mkdtempSync(path.join(os.tmpdir(), 'carrier-test-'));
  const base = `http://127.0.0.1:${port}`;
  const python = path.join(__dirname, '.venv', 'bin', 'python');
  const server = spawn(fs.existsSync(python) ? python : 'python3', ['app.py', '--port', String(port), '--data', data], {
    cwd: __dirname, stdio: ['ignore', 'ignore', 'pipe'],
    env: { PATH: process.env.PATH, PYTHONDONTWRITEBYTECODE: '1' },
  });
  // Never log the browser request URLs or pairing codes.
  server.stderr.resume();
  let browser;
  try {
    await waitForApp(server, base);
    const useInstalled = !fs.existsSync(chromium.executablePath());
    browser = await chromium.launch({ headless: true, channel: useInstalled ? 'chrome' : undefined });
    await test(browser, base);
  } finally {
    if (server.exitCode == null && !server.signalCode) {
      const exited = once(server, 'exit');
      server.kill('SIGTERM');
      await exited;
    }
    fs.rmSync(data, { recursive: true, force: true });
    if (browser) await browser.close();
  }
}

main().catch(error => {
  console.error(error.stack.replace(/https?:\/\/127\.0\.0\.1:\d+\/\S+/g, '[local URL]'));
  process.exitCode = 1;
});
