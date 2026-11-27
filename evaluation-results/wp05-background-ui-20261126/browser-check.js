// WP-05 browser check (playwright-cli run-code). Backend on 127.0.0.1:8011 with the test-only fake: provider
// (ATLAS_FAKE_MODEL_DELAY_SECONDS=3), its own atlas_browser database and embeddings off; frontend preview on :5180.
// Covers: upload, navigate away and back; ask, navigate away and back; refresh mid-answer; stop; retry;
// two tabs on one conversation. Each step records what it observed; any failed wait throws.
async page => {
  const ui = 'http://127.0.0.1:5180', api = 'http://127.0.0.1:8011'
  const out = 'C:/Users/there/Downloads/atlas/evaluation-results/wp05-background-ui-20261126/'
  const fixture = 'C:/Users/there/Downloads/atlas/backend/tests/fixtures/manual_exam/controlled/maintenance-rev-a.pdf'
  const steps = []
  const shot = name => page.screenshot({ path: out + name + '.png', fullPage: true })
  const json = async path => (await page.request.get(api + path)).json()
  const banners = p => p.getByText('Test model, not a real answer')
  const ask = async (p, text) => {
    await p.locator('textarea').fill(text)
    await p.getByRole('button', { name: 'Ask Copilot' }).click()
  }

  // B01/B02: upload, navigate away, come back; the run kept going and its log replays.
  await page.goto(ui + '/workflows/documents')
  await page.locator('input[type=file]').setInputFiles(fixture)
  const before = new URL(page.url()).searchParams.get('run')
  await page.getByRole('button', { name: /Ingest 1 document/ }).click()
  await page.waitForURL(url => !!url.searchParams.get('run') && url.searchParams.get('run') !== before)
  const uploadRun = new URL(page.url()).searchParams.get('run')
  await page.goto(ui + '/home')
  await page.goto(ui + '/workflows/documents')
  await page.waitForURL(new RegExp('run=' + uploadRun))
  await page.getByText(/Document ingestion finished/).first().waitFor({ timeout: 60000 })
  await page.getByText(/Searchable by keyword; semantic index 0 of \d+/).first().waitFor()
  steps.push({ step: 'upload, navigate away and back', run: uploadRun, status: (await json('/api/runs/' + uploadRun)).status })
  await shot('01-upload-after-return')

  const doc = (await json('/api/documents')).find(d => d.filename === 'maintenance-rev-a.pdf').id

  // B09: ask, navigate away while it runs (the activity panel lists it), come back to the answer.
  await page.goto(ui + '/ask?document=' + doc)
  await ask(page, 'What does the maintenance procedure require?')
  await page.waitForURL(/conversation=/)
  const conversation = new URL(page.url()).searchParams.get('conversation')
  await page.goto(ui + '/home')
  await page.getByRole('region', { name: 'Active runs' }).first().getByText('Answer').waitFor({ timeout: 10000 })
  await shot('02-activity-while-answering')
  await page.goto(ui + '/ask?conversation=' + conversation)
  await banners(page).first().waitFor({ timeout: 90000 })
  let conv = await json('/api/conversations/' + conversation)
  steps.push({ step: 'ask, navigate away and back', conversation, runs: conv.runs.map(r => r.status) })
  await shot('03-answer-after-return')

  // B10: refresh mid-answer reattaches to the same run.
  await ask(page, 'How is the maintenance recorded?')
  await page.getByRole('button', { name: 'Stop' }).waitFor()
  await page.reload()
  await page.getByRole('button', { name: 'Stop' }).waitFor({ timeout: 10000 })
  await shot('04-reattached-after-refresh')
  await banners(page).nth(1).waitFor({ timeout: 90000 })
  conv = await json('/api/conversations/' + conversation)
  steps.push({ step: 'refresh mid-answer', runs: conv.runs.map(r => r.status), assistant_turns: conv.turns.filter(t => t.role === 'assistant').length })

  // Stop cancels the run; Retry starts a linked new run.
  await ask(page, 'Which tools does the procedure list?')
  await page.getByRole('button', { name: 'Stop' }).click()
  await page.getByText(/Stopped\. Retry starts a new run\./).waitFor({ timeout: 20000 })
  await shot('05-stopped')
  conv = await json('/api/conversations/' + conversation)
  steps.push({ step: 'stop', last_run: conv.runs.at(-1).status })
  await page.getByRole('button', { name: 'Retry' }).click()
  await banners(page).nth(2).waitFor({ timeout: 90000 })
  conv = await json('/api/conversations/' + conversation)
  steps.push({ step: 'retry', last_run: conv.runs.at(-1).status, linked_to: conv.runs.at(-1).parent_id === conv.runs.at(-2).id })
  await shot('06-retried')

  // B12: two tabs on one conversation both follow the same run; no duplicate turn.
  const second = await page.context().newPage()
  await ask(page, 'What safety checks come first?')
  await page.getByRole('button', { name: 'Stop' }).waitFor()
  await second.goto(page.url())
  await second.getByRole('button', { name: 'Stop' }).waitFor({ timeout: 10000 })
  await Promise.all([banners(page).nth(3).waitFor({ timeout: 90000 }), banners(second).nth(3).waitFor({ timeout: 90000 })])
  await second.screenshot({ path: out + '07-second-tab.png', fullPage: true })
  await shot('07-first-tab')
  conv = await json('/api/conversations/' + conversation)
  const users = conv.turns.filter(t => t.role === 'user').length
  steps.push({ step: 'two tabs', user_turns: users, assistant_turns: conv.turns.filter(t => t.role === 'assistant').length, runs: conv.runs.length })
  if (users !== 4) throw new Error('Expected 4 user turns, found ' + users)
  await second.close()
  return JSON.stringify({ result: 'PASSED', steps }, null, 2)
}
