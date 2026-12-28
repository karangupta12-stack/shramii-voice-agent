import { test, expect } from '@playwright/test'

// Opt in only on a newly seeded, isolated server. Each case commits real workflow turns.
test.skip(process.env.RUN_DEMO !== 'yes', 'Requires dedicated demo records and free Groq quota')
test.beforeEach(async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: 'Simulate call' }).click()
})

async function action(page, name, result) {
  const reply = page.waitForResponse(
    (r) => r.url().includes('/workflows/') && r.request().method() === 'POST',
    { timeout: 50000 },
  )
  await page.getByRole('button', { name, exact: true }).click()
  const res = await reply
  const payload = await res.json()
  expect(res.ok(), payload.error || String(res.status())).toBeTruthy()
  if (result) expect(payload.action || payload.stage).toBe(result)
  await expect(page.getByRole('status')).toHaveCount(0)
  await expect(page.locator('.chat .badge')).toHaveText(payload.stage.replaceAll('_', ' '))
}

async function start(page, visit) {
  await page.locator('.picker select').selectOption(String(visit))
  await action(page, 'Start call', 'calling')
  await expect(page.getByRole('log')).toContainText('Hello')
}

test('confirmation, FAQ, retained slot and reload', async ({ page }) => {
  await start(page, 5)
  await action(page, '1 Confirm', 'details')
  await page.getByLabel('Customer message').fill('What are your service hours?')
  await action(page, 'Send reply', 'details')
  await expect(page.getByRole('log')).toContainText('faq.hours')
  await page.reload()
  await page.getByRole('button', { name: 'Simulate call' }).click()
  await page.locator('.picker select').selectOption('5')
  await page
    .getByLabel('Customer message')
    .fill('My fridge is leaking near Moonberry Park. Come 09:00-11:00.')
  await action(page, 'Send reply', 'retain')
  await expect(page.locator('dl')).toContainText('Moonberry')
})

test('full slot, offer and explicit acceptance', async ({ page }) => {
  await start(page, 2)
  await action(page, '3 Reschedule', 'details')
  await action(page, '5. Full morning slot', 'offer_alternatives')
  await action(page, 'Accept 14:00-16:00', 'reschedule')
  await expect(page.locator('.info').first()).toContainText('14:00-16:00')
})

test('invalid input, lost response replay and no answer', async ({ page }) => {
  await start(page, 3)
  await page.getByLabel('Send reply').click()
  await expect(page.getByRole('alert')).toContainText('Enter')
  const bodies = []
  await page.route('**/workflows/respond', async (route) => {
    bodies.push(route.request().postData())
    if (bodies.length === 1) {
      await route.fetch()
      await route.abort()
    } else await route.continue()
  })
  await page.getByText('1. Invalid key').click()
  await action(page, 'Retry', 'calling')
  expect(bodies[0]).toEqual(bodies[1])
  await expect(page.locator('.sent')).toHaveCount(1)
  await action(page, '2. No answer', 'retry_call')
})

test('absence and ambiguous preference', async ({ page }) => {
  await start(page, 6)
  await action(page, '1 Confirm', 'details')
  await action(page, '3. Not at home', 'details')
  await expect(page.getByRole('log')).toContainText('cancel or reschedule')
  await start(page, 7)
  await action(page, '1 Confirm', 'details')
  await action(page, '4. Unclear time', 'details')
  await expect(page.getByRole('log')).toContainText('Which time window')
})

test('urgent and unknown price go to review', async ({ page }) => {
  await start(page, 4)
  await action(page, '1 Confirm', 'details')
  await action(page, '6. Burning smell', 'human_handoff')
  await start(page, 8)
  await action(page, '7. Unknown repair cost', 'human_handoff')
  await page.locator('nav button').nth(3).click()
  await expect(page.getByText('View conversation')).toHaveCount(2)
})

test('cancellation promotes waiting customer', async ({ page }) => {
  await start(page, 1)
  await action(page, '2 Cancel', 'promote_waiting')
  await page.locator('nav button').nth(2).click()
  await expect(page.getByText(/Promoted/).first()).toBeVisible()
})

test('opt out blocks calls', async ({ page }) => {
  await start(page, 9)
  await action(page, '8. No further calls', 'opt_out')
  await expect(page.getByText(/Calls blocked/)).toBeVisible()
  await expect(page.getByText('Start call')).toHaveCount(0)
})

test.afterEach(async ({ page }, info) => {
  const simulated =
    info.title.includes('lost response') || info.title.includes('mobile reply failure')
  const errors = (await page.consoleMessages()).filter(
    (m) => m.type() === 'error' && !(simulated && m.text().startsWith('Failed to load resource')),
  )
  expect(errors).toHaveLength(0)
  expect(await page.pageErrors()).toHaveLength(0)
})

test('filters, appointment flags, activity, review links and date recovery', async ({ page }) => {
  await page.locator('nav button').first().click()
  await page.getByLabel('Refresh records').click()
  const search = page.getByPlaceholder('Find customer, appliance or technician')
  await search.fill('tara')
  await expect(page.locator('tbody tr')).toHaveCount(1)
  await expect(page.locator('tbody')).toContainText('pending')
  await expect(page.locator('tbody')).toContainText('Opted out')
  await search.clear()
  const filter = page.getByLabel('Booking status')
  await filter.selectOption('confirmed')
  await expect(page.locator('tbody tr')).toHaveCount(5)
  await expect(page.locator('tbody tr').filter({ hasText: 'Vivek' })).toContainText('Human review')
  await filter.selectOption('cancelled')
  await expect(page.locator('tbody tr')).toHaveCount(1)
  await page.getByRole('button', { name: 'Open Asha Nair' }).click()
  await expect(page.locator('.info').first()).toContainText('cancelled')
  await page.locator('nav button').first().click()
  await page.getByLabel('View schedule').click()
  await expect(page.locator('.slot')).toHaveCount(12)
  await expect(page.locator('.free')).toHaveCount(2)
  await page.locator('.slot').filter({ hasText: 'Tara' }).click()
  await expect(page.getByText(/Calls blocked/)).toBeVisible()
  await page.locator('nav button').first().click()
  await page.locator('.reviewLink').click()
  await page.getByText('View conversation').first().click()
  await expect(page.locator('.chat .badge')).toHaveText('human review')
  await page.locator('nav button').first().click()
  await page.getByText('View all').click()
  await page.locator('.event').filter({ hasText: 'Awaiting manual retry' }).first().click()
  await expect(page.locator('.info').last()).toContainText('Awaiting manual retry')
  await page.locator('nav button').nth(4).click()
  await page.getByText('Try scenarios').click()
  await expect(page.getByText('Test scenarios')).toBeVisible()
  await page.getByLabel('Service date').fill('2000-01-01')
  await page.getByRole('button', { name: 'Tomorrow', exact: true }).click()
  await expect(page.locator('.picker select option')).toHaveCount(11)
})

test('mobile reply failure retains the exact Hindi message on retry', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.locator('.picker select').selectOption('7')
  const bodies = []
  await page.route('**/workflows/respond', async (route) => {
    bodies.push(route.request().postDataJSON())
    await route.fulfill({ status: 503, json: { error: 'rate_limited' } })
  })
  await page.getByLabel('Customer message').fill('दोपहर २ से ४ बजे')
  await page.getByLabel('Send reply').click()
  await expect(page.getByRole('alert')).toContainText('Retry')
  await expect(page.getByLabel('Send reply')).toBeDisabled()
  await page.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect.poll(() => bodies.length).toBe(2)
  expect(bodies[0]).toEqual(bodies[1])
  expect(bodies[1].response).toBe('दोपहर २ से ४ बजे')
})

test('declining alternatives hands off without releasing the appointment', async ({ page }) => {
  await start(page, 10)
  await action(page, '3 Reschedule', 'details')
  await action(page, '5. Full morning slot', 'offer_alternatives')
  await action(page, 'Decline', 'human_handoff')
  await expect(page.locator('.info').first()).toContainText('16:00-18:00')
})
