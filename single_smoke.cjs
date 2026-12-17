// Local-only UI test for one-probe mode. Each role runs in a fresh workspace.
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

const roles = { dots: 'ChatGPT Dots', muse: 'Meta Muse', duet: 'Claude Duet', pickle: 'Pickle' };
const question = '[테스트] 검정 운동화 275 재고 확인';

async function localApp(run) {
  const socket = net.createServer();
  socket.listen(0, '127.0.0.1');
  await once(socket, 'listening');
  const port = socket.address().port;
  await new Promise(resolve => socket.close(resolve));
  const origin = `http://127.0.0.1:${port}`;
  const data = fs.mkdtempSync(path.join(os.tmpdir(), 'carrier-single-'));
  const python = path.join(__dirname, '.venv', 'bin', 'python');
  const proc = spawn(fs.existsSync(python) ? python : 'python3', [
    'app.py', '--port', String(port), '--data', data,
  ], {
    cwd: __dirname, stdio: 'ignore',
    env: { PATH: process.env.PATH, PYTHONDONTWRITEBYTECODE: '1' },
  });
  try {
    for (let i = 0; i < 80; i++) {
      assert.equal(proc.exitCode, null, 'Server exited too early');
      const res = await fetch(origin + '/health', {
        redirect: 'error', signal: AbortSignal.timeout(1000),
      }).catch(() => null);
      if (res?.ok) return await run(origin);
      await delay(100);
    }
    throw new Error('Local server did not respond');
  } finally {
    if (proc.exitCode == null && !proc.signalCode) {
      const stopped = once(proc, 'exit');
      proc.kill('SIGTERM');
      await stopped;
    }
    fs.rmSync(data, { recursive: true, force: true });
  }
}

async function phase(page, target) {
  // Require the owner's actual JavaScript poller to update the page.
  await page.locator(`[data-phase="${target}"]`).waitFor({ timeout: 8000 });
}

async function localLink(owner, pattern) {
  assert.equal(await owner.locator('#probe textarea, #probe [data-copy]').count(), 0);
  await owner.getByText('이 Mac에서만 열립니다. 비서 앱에 보내지 마세요.').waitFor();
  const link = owner.locator('#probe a[target="_blank"]');
  const href = await link.getAttribute('href');
  assert.match(href, pattern);
  return href;
}

async function quickProbe(owner, agent, allowed, baseURL) {
  const csrf = await owner.locator('#single-test input[name=csrf]').inputValue();
  const start = await owner.request.post('/probe', {
    form: { csrf, action: 'start', transport: 'quick-local', agent: 'dots' },
    headers: { Origin: baseURL }, maxRedirects: 0,
  });
  assert.equal(start.status(), 303);
  await owner.goto('/probe');
  await phase(owner, 'waiting');
  const link = await localLink(owner, /^http:\/\/127\.0\.0\.1:\d+\/test\/[\w-]+$/);
  const sandbox = new URL(link).origin;
  assert.notEqual(sandbox, baseURL);
  allowed.add(sandbox);

  // Check every response, including the redirects from the two form actions.
  const cookies = [];
  agent.on('response', response => cookies.push(response.headerValue('set-cookie')));
  await agent.setViewportSize({ width: 320, height: 680 });
  await agent.goto(link);
  assert.equal(await agent.locator('input:not([type=hidden]), a').count(), 0);
  assert.equal(await agent.locator('strong').count(), 0);
  assert.equal((await (await owner.request.get('/probe/status')).json()).phase, 'waiting');
  await agent.getByRole('button', { name: '테스트 요청 보내기', exact: true }).click();
  const text = await agent.locator('strong').innerText();
  assert.match(text, /검정 275 재고 있음/);
  const code = text.match(/확인 단어 ([A-F0-9]{6})/);
  assert.ok(code, 'Missing verification word');
  await phase(owner, 'replied');
  assert.equal((await agent.context().cookies()).length, 0);
  await agent.getByRole('button', { name: '결과 확인', exact: true }).click();
  await agent.getByText('결과 확인이 기록됐습니다.').waitFor();
  assert.equal((await agent.context().cookies()).length, 0);
  assert.ok(cookies.length >= 5);
  assert.ok((await Promise.all(cookies)).every(value => !value), 'Cookie issued by quick probe');
  await phase(owner, 'ack');
  await owner.locator('input[name=word]').fill(code[1]);
  await owner.locator('button[value=compare]').click();
  await phase(owner, 'matched');
  await owner.goto('/');
  assert.equal(await owner.locator('.task, .agent .status.active').count(), 0);
  await owner.locator('#single-test').waitFor({ state: 'attached' });
}

async function runProbe(browser, baseURL, source, quick = false) {
  const recipient = source === 'muse' ? 'dots' : 'muse';
  const errors = [];
  const allowed = new Set([baseURL]);
  async function freshPage() {
    const context = await browser.newContext({ baseURL, locale: 'ko-KR', serviceWorkers: 'block' });
    context.setDefaultTimeout(4000);
    await context.route('**/*', route => {
      const url = new URL(route.request().url());
      if (allowed.has(url.origin) && url.pathname !== '/gateway') return route.continue();
      errors.push('Unexpected non-local or gateway request');
      return route.abort();
    });
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    return page;
  }
  const owner = await freshPage();
  const agent = await freshPage();
  try {
    await owner.goto('/');
    assert.equal(await owner.locator('.task').count(), 0);
    for (const form of ['#single-test', '#light-pair']) {
      const route = owner.locator(form + ' select[name=transport]');
      assert.equal(await route.inputValue(), '');
      assert.equal(await route.evaluate(select => select.validity.valueMissing), true);
    }
    assert.equal(await owner.locator('#triggers [data-copy]').count(), 0);
    if (quick) {
      await quickProbe(owner, agent, allowed, baseURL);
      assert.deepEqual(errors, []);
      console.log('PASS quick-local Dots simulation → two actions → matched, no agent cookies or pairing');
      return;
    }
    const form = owner.locator('#single-test');
    await form.locator('select[name=agent]').selectOption(source);
    await form.locator('select[name=transport]').selectOption('local');
    await form.locator('button[type=submit]').click();
    await owner.waitForURL(baseURL + '/probe');
    await phase(owner, 'waiting');
    const link = await localLink(owner, /^http:\/\/127\.0\.0\.1:\d+\/join\/[\w-]+$/);
    const sandbox = new URL(link).origin;
    assert.notEqual(sandbox, baseURL, 'The probe should have an isolated listener');
    allowed.add(sandbox);
    assert.equal((await agent.goto(sandbox + '/')).status(), 404);
    await agent.goto(link);
    await agent.getByRole('button', { name: '연결 확인', exact: true }).click();
    assert.ok((await agent.locator('h1').innerText()).includes(roles[source]));
    await phase(owner, 'visited');
    assert.equal(await owner.locator('#probe a[target="_blank"]').count(), 0);

    await agent.locator('#send select[name=recipient]').selectOption(recipient);
    await agent.getByRole('button', { name: '275 재고 예시' }).click();
    assert.equal(await agent.locator('#send textarea[name=question]').inputValue(), question);
    await agent.locator('#send button[type=submit]').click();
    const reply = agent.locator('.task[data-state=replied]');
    await agent.reload();
    assert.equal(await agent.locator('.task').count(), 1);
    const text = await reply.innerText();
    assert.ok(text.includes(roles[source] + ' → ' + roles[recipient]));
    assert.ok(text.includes('275 재고 있음'));
    const code = (await reply.locator('.answer').innerText()).match(/\b[A-Fa-f0-9]{6}\b/);
    assert.ok(code, 'Missing reply verification word');
    await phase(owner, 'replied');
    assert.equal(await owner.locator('input[name=word]').count(), 0);
    await reply.locator('button[value=ack]').click();
    await phase(owner, 'ack');
    const status = await (await owner.request.get('/probe/status')).json();
    assert.equal(status.phase, 'ack');
    assert.ok(!('word' in status || 'message' in status || 'ticket' in status));
    const incorrect = code[0] === '000000' ? '000001' : '000000';
    await owner.locator('input[name=word]').fill(incorrect);
    await owner.locator('button[value=compare]').click();
    await phase(owner, 'ack');
    await owner.getByText('단어가 일치하지 않습니다.', { exact: false }).waitFor();
    await owner.locator('input[name=word]').fill(code[0]);
    await owner.locator('button[value=compare]').click();
    await phase(owner, 'matched');
    await owner.goto('/');
    await owner.locator('#single-test').waitFor({ state: 'attached' });
    assert.equal(await owner.locator('.task').count(), 0, 'Probe leaked into owner tasks');
    assert.deepEqual(errors, []);
    console.log('PASS local probe', source, '→ simulated', recipient, '→ ack → mismatch → matched, polling and isolation');
  } finally {
    await Promise.all([owner.context().close(), agent.context().close()]);
  }
}

async function main() {
  const browser = await chromium.launch({
    headless: true, channel: fs.existsSync(chromium.executablePath()) ? undefined : 'chrome',
  });
  try {
    const results = await Promise.allSettled([
      ...Object.keys(roles).map(source => localApp(origin => runProbe(browser, origin, source))),
      localApp(origin => runProbe(browser, origin, 'dots', true)),
    ]);
    for (const result of results) if (result.status === 'rejected') throw result.reason;
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error.stack.replace(/https?:\/\/127\.0\.0\.1:\d+\/\S+/g, '[local URL]'));
  process.exitCode = 1;
});
