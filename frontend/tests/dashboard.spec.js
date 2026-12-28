import { test, expect } from '@playwright/test'

test('overview matches Django and mobile navigation fits', async ({ page, request }) => {
  const day = await (await request.get('/api/v1/schedules/summary')).json()
  await page.goto('/')
  await expect(page.locator('.metrics strong')).toHaveText([
    String(
      (await (await request.get('/api/v1/visits')).json()).filter(
        (v) => v.current_visit_date === day.date,
      ).length,
    ),
    String(day.confirmed_appointments),
    String(day.awaiting_confirmation),
    String(day.remaining_waiting_list),
  ])
  await page.setViewportSize({ width: 390, height: 844 })
  for (const button of await page.locator('nav button').all()) {
    await button.click()
    expect(await button.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBeTruthy()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  }
  await page.locator('nav button').first().click()
  await page.getByLabel('Service date').fill('2000-01-01')
  await expect(page.getByText('No visits for this service date')).toBeVisible()
})

test('loading, failed connection and retry', async ({ page }) => {
  let release
  const pause = new Promise((resolve) => {
    release = resolve
  })
  await page.route(
    '**/api/v1/visits',
    async (route) => {
      await pause
      await route.abort()
    },
    { times: 1 },
  )
  await page.goto('/')
  await expect(page.getByRole('status')).toBeVisible()
  release()
  await expect(page.getByRole('alert')).toBeVisible()
  await page.getByText('Retry', { exact: true }).click()
  await expect(page.locator('.metrics')).toBeVisible()
})
