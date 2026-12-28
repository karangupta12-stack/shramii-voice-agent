import { useState, useEffect, useRef } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AudioLines, PhoneCall, PhoneMissed, Send, RotateCw, ListChecks } from 'lucide-react'
import { request, label, tomorrow, time, timestampIST } from './api'
import { Avatar, Badge, BookingStatus, Empty } from './screens'

const scenarios = [
  ['Invalid key', 'calling', '7'],
  ['No answer', 'calling', null],
  ['Not at home', 'details', 'I will not be home.'],
  ['Unclear time', 'details', 'After lunch, maybe.'],
  ['Full morning slot', 'details', 'It is leaking near Moonberry Park. Come 09:00-11:00.'],
  ['Burning smell', 'details', 'There is a burning smell.'],
  ['Unknown repair cost', 'calling', 'How much will the repair cost?'],
  ['No further calls', 'calling', 'Stop calling me.'],
]

export default function Simulator(props) {
  const { rows, visit, select, busy } = props
  const v = rows.find((r) => r.id === visit) || rows[0]
  if (!v) return <Empty>No visits on this date. Select a seeded service date.</Empty>
  return (
    <>
      <label className="picker">
        Customer & visit
        <select disabled={busy} value={v.id} onChange={(e) => select(Number(e.target.value))}>
          {rows.map((r) => (
            <option key={r.id} value={r.id}>
              #{r.id} · {r.customer.name} · {r.appliance_type}
            </option>
          ))}
        </select>
      </label>
      <Conversation key={v.id} {...props} v={v} />
    </>
  )
}

function Conversation({ v, turns, date, busy, lock }) {
  const client = useQueryClient()
  const [text, setText] = useState('')
  const [error, setError] = useState('')
  const storage = 'shramii:' + date + ':' + v.id
  const [retry, setRetry] = useState(() => JSON.parse(sessionStorage.getItem(storage)))
  const id = v.latest?.workflow_id
  const checkpoint = useQuery({
    queryKey: ['workflow', id, v.latest?.revision],
    queryFn: () => request('workflows/' + id),
    enabled: !!id,
  })
  const s = checkpoint.data || v.latest
  const details = useQuery({
    queryKey: ['details', id, s?.detail_revision],
    queryFn: () => request('details/' + id),
    enabled: s?.detail_revision != null,
  })
  const history = turns.filter((t) => t.state.visit_id === v.id).reverse()
  const log = useRef(null)
  useEffect(() => {
    log.current.scrollTop = log.current.scrollHeight
  }, [history.length, busy])
  const active = s && !['finished', 'human_review'].includes(s.stage)
  const canStart =
    !active &&
    !v.customer.do_not_call &&
    date === tomorrow() &&
    v.booking_status === 'pending' &&
    v.appointment &&
    !s?.human_handoff
  const disabled = busy || checkpoint.isFetching || !!retry || !!s?.error || checkpoint.isError

  function remember(body) {
    if (body) sessionStorage.setItem(storage, JSON.stringify(body))
    else sessionStorage.removeItem(storage)
    setRetry(body)
  }
  async function send(payload, original) {
    if (busy) return
    const body = original || {
      event_id: crypto.randomUUID(),
      ...(payload ? { workflow_id: id, revision: s.revision, ...payload } : { visit_id: v.id }),
    }
    lock(true)
    setError('')
    try {
      remember(body)
      await request('workflows/' + (body.workflow_id ? 'respond' : 'start'), body)
      remember(null)
      setText('')
    } catch (err) {
      if ([400, 404, 409].includes(err.status)) remember(null)
      setError(err.status ? err.message : 'Connection interrupted. Retry the same event.')
    } finally {
      await client.invalidateQueries()
      lock(false)
    }
  }
  const pending =
    retry ||
    (s?.error && history.at(-1)?.customer
      ? {
          event_id: s.event_id,
          workflow_id: id,
          revision: s.revision - 1,
          response: history.at(-1).customer,
        }
      : null)
  function submit(e) {
    e.preventDefault()
    if (!text.trim()) return setError('Enter a customer message.')
    send({ response: text })
  }
  return (
    <div className="overview simulator">
      <div className="stack">
        <article className="chat">
          <div className="bar">
            <h2>
              <AudioLines size={19} />
              Conversation
            </h2>
            <Badge value={s?.stage || 'ready'} />
          </div>
          <div ref={log} className="log" role="log">
            {!s && (
              <Empty>
                <span>Start a text call with {v.customer.name}</span>
              </Empty>
            )}
            {history.map(({ state, customer, greeting, timestamp }) => (
              <div key={state.event_id}>
                {greeting && (
                  <small className="mb-3 text-center">
                    Call started · {timestampIST(timestamp)}
                  </small>
                )}
                {customer && (
                  <div className="bubble sent">
                    <small>
                      {v.customer.name} · {time(timestamp)}
                    </small>
                    {customer}
                  </div>
                )}
                <div className="bubble">
                  <small>Shramii · {time(timestamp)}</small>
                  {greeting || state.message}
                  {state.source_ids?.length > 0 && (
                    <small>Sources · {state.source_ids.join(', ')}</small>
                  )}
                </div>
              </div>
            ))}
            {busy && <p role="status">Processing…</p>}
          </div>
          <div className="controls">
            {(error || checkpoint.isError || pending) && !busy && (
              <div className="notice" role="alert">
                {error ||
                  (checkpoint.isError
                    ? 'Checkpoint unavailable. Refresh to resume.'
                    : 'Unresolved message. Retry the original event.')}
                {pending && (
                  <button onClick={() => send(null, pending)}>
                    <RotateCw size={15} />
                    Retry
                  </button>
                )}
              </div>
            )}
            {canStart && (
              <button className="primary" disabled={disabled} onClick={() => send()}>
                <PhoneCall size={16} />
                Start call
              </button>
            )}
            {!active && !canStart && (
              <p>
                {v.customer.do_not_call
                  ? 'Opted out · Calls blocked'
                  : s
                    ? 'Conversation closed'
                    : 'Only pending reservations for tomorrow can be called.'}
              </p>
            )}
            {s?.stage === 'calling' && (
              <div className="keys">
                {['Confirm', 'Cancel', 'Reschedule'].map((action, i) => (
                  <button
                    disabled={disabled}
                    key={action}
                    onClick={() => send({ response: String(i + 1) })}
                  >
                    <b>{i + 1}</b>
                    {action}
                  </button>
                ))}
                <button disabled={disabled} onClick={() => send({ response: '7' })}>
                  7 · Invalid
                </button>
                <button disabled={disabled} onClick={() => send({ no_answer: true })}>
                  <PhoneMissed size={15} />
                  No answer
                </button>
              </div>
            )}
            {s?.stage === 'offer' && (
              <div className="keys">
                {s.alternative_slots.map((slot) => (
                  <button
                    className="primary"
                    key={slot.slot_id}
                    disabled={disabled}
                    onClick={() =>
                      send({ decision_id: s.decision_id, accept: true, slot_id: slot.slot_id })
                    }
                  >
                    Accept {slot.time}
                  </button>
                ))}
                <button
                  disabled={disabled}
                  onClick={() => send({ decision_id: s.decision_id, accept: false })}
                >
                  Decline
                </button>
              </div>
            )}
            {active && (
              <form onSubmit={submit} className="flex gap-2">
                <input
                  aria-label="Customer message"
                  placeholder="Reply in English, Hindi or Hinglish"
                  value={text}
                  disabled={disabled}
                  maxLength={s.stage === 'calling' ? 500 : 1500}
                  onChange={(e) => setText(e.target.value)}
                />
                <button className="primary" disabled={disabled} aria-label="Send reply">
                  <Send size={17} />
                </button>
              </form>
            )}
          </div>
        </article>
        <article>
          <div className="bar">
            <h2>
              <ListChecks size={18} />
              Test scenarios
            </h2>
          </div>
          <div className="p-4">
            <small>
              Start a call for 1–2 and 7–8. Confirm first for 3, 4 and 6. For 5, press 3 on an 11:00
              visit while 09:00 is full.
            </small>
            <div className="keys">
              {scenarios.map(([name, stage, response], i) => (
                <button
                  key={name}
                  disabled={disabled || s?.stage !== stage}
                  title={response || name}
                  onClick={() => send(response ? { response } : { no_answer: true })}
                >
                  {i + 1}. {name}
                </button>
              ))}
            </div>
          </div>
        </article>
      </div>
      <div className="stack">
        <article className="info">
          <h2>
            <Avatar name={v.customer.name} />
            {v.customer.name}
          </h2>
          <p>
            Visit #{v.id} · {v.appliance_type}
          </p>
          <p>
            {v.appointment
              ? v.appointment.time + ' IST · ' + v.appointment.technician_name
              : 'No active reservation'}
          </p>
          <BookingStatus visit={v} />
        </article>
        <article className="info">
          <h2>Extracted details</h2>
          {details.isError ? (
            <p>Details unavailable. Refresh to retry.</p>
          ) : details.isFetching ? (
            <p>Loading…</p>
          ) : (
            <dl>
              {['problem', 'landmark', 'preferred_time', 'language', 'urgency'].map((key) => (
                <div key={key}>
                  <dt>{label(key)}</dt>
                  <dd>{details.data?.details[key] || '—'}</dd>
                </div>
              ))}
            </dl>
          )}
        </article>
        <article className="info">
          <h2>Workflow decision</h2>
          {s?.human_handoff && <Badge value="human_review" />}
          <p className="capitalize">{label(s?.action || s?.next_action)}</p>
          <small>{s?.handoff_reason || s?.reason || 'No decision recorded'}</small>
        </article>
      </div>
    </div>
  )
}
