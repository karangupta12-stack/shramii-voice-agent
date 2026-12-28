export async function request(path, body) {
  const res = await fetch('/api/v1/' + path, {
    method: body ? 'POST' : 'GET',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(45000),
  })
  const data = await res.json().catch(() => null)
  if (!res.ok || !data) {
    const messages = {
      400: 'Check your reply or choose an offered window.',
      404: 'Record unavailable. Refresh the dashboard.',
      409: 'This visit changed or is ineligible. Refresh before continuing.',
    }
    const message = data?.error
      ? 'Detail extraction failed. Retry the same message.'
      : messages[res.status] || 'Cannot reach the service. Check Django and the databases.'
    throw Object.assign(new Error(message), { status: res.status })
  }
  return data
}

export function tomorrow() {
  return new Date(Date.now() + (24 + 5.5) * 3600000).toISOString().slice(0, 10)
}

export async function loadDay(date) {
  const [summary, visits, customers, techs, slots, turns, queue] = await Promise.all(
    [
      'schedules/summary?date=' + date,
      'visits',
      'customers',
      'technicians',
      'time-slots',
      'workflows/history?date=' + date,
      'waiting-list',
    ].map((path) => request(path)),
  )
  const rows = visits
    .filter((v) => v.current_visit_date === date)
    .map((v) => ({
      ...v,
      customer: customers.find((c) => c.id === v.customer_id),
      appointment: summary.appointments.find((a) => a.visit_id === v.id),
      promoted: queue.some(
        (q) =>
          q.customer_id === v.customer_id && q.requested_date === date && q.status === 'promoted',
      ),
      latest: turns.find((t) => t.state.visit_id === v.id)?.state,
    }))
  return { summary, rows, turns, slots, techs: techs.filter((t) => t.active) }
}

export const label = (value) =>
  value === 'retry_call' ? 'Awaiting manual retry' : value?.replaceAll('_', ' ') || '—'
export const timestampIST = (date) =>
  new Date(date).toLocaleString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'Asia/Kolkata',
  }) + ' IST'
export const time = (date) =>
  new Date(date).toLocaleTimeString('en-GB', {
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'Asia/Kolkata',
  })
export const titleDate = (date) =>
  new Date(date + 'T12:00').toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  })
