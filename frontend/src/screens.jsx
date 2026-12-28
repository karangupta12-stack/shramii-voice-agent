import { useState } from 'react'
import {
  ArrowRight,
  CalendarDays,
  CircleCheck,
  Clock3,
  Users,
  Search,
  ChevronRight,
  AudioLines,
  Wrench,
  PhoneCall,
  Inbox,
} from 'lucide-react'
import { label, timestampIST } from './api'

export function Badge({ value }) {
  return <span className={'badge ' + value}>{label(value)}</span>
}
export function BookingStatus({ visit }) {
  return (
    <div>
      <Badge value={visit.booking_status} />
      {visit.customer.do_not_call && <small>Opted out</small>}
      {visit.appointment?.human_handoff && <small>Human review</small>}
    </div>
  )
}
export function Empty({ children }) {
  return (
    <div className="empty">
      <Inbox size={25} />
      {children}
    </div>
  )
}
export function Avatar({ name }) {
  return (
    <span className={'avatar tone' + (name.charCodeAt(0) % 5)}>
      {name
        .split(' ')
        .map((p) => p[0])
        .join('')}
    </span>
  )
}
export function Overview(props) {
  const { rows, summary: s, open, go, techs, slots, turns } = props
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const shown = rows.filter(
    (r) =>
      (!status || r.booking_status === status) &&
      [r.customer.name, r.appliance_type, r.appointment?.technician_name]
        .join(' ')
        .toLowerCase()
        .includes(search.toLowerCase()),
  )
  const moved = new Set(
    turns.filter((t) => t.state.action === 'reschedule').map((t) => t.state.visit_id),
  )
  const metrics = [
    ['Repair visits', rows.length, CalendarDays],
    ['Confirmed', s.confirmed_appointments, CircleCheck],
    ['Awaiting confirmation', s.awaiting_confirmation, Clock3],
    ['Waiting list', s.remaining_waiting_list, Users],
  ]
  return (
    <>
      <div className="metrics">
        {metrics.map(([name, count, Icon], i) => (
          <article key={name}>
            <span className={'metricIcon tone' + i}>
              <Icon size={20} />
            </span>
            <div>
              <small>{name}</small>
              <strong>{count}</strong>
            </div>
          </article>
        ))}
      </div>
      <div className="overview">
        <article className="visits">
          <div className="bar">
            <h2>Repair visits</h2>
            <select
              aria-label="Booking status"
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              <option value="">All statuses</option>
              {[...new Set(rows.map((v) => v.booking_status))].map((v) => (
                <option key={v} value={v}>
                  {label(v)}
                </option>
              ))}
            </select>
          </div>
          <label className="search">
            <Search size={16} />
            <input
              placeholder="Find customer, appliance or technician"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          {shown.length ? (
            <div className="tableWrap">
              <table>
                <thead>
                  <tr>
                    {['Customer', 'Appliance', 'Time (IST)', 'Status', ''].map((t) => (
                      <th key={t}>{t}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {shown.map((v) => (
                    <tr key={v.id}>
                      <td>
                        <button className="person" onClick={() => open(v.id)}>
                          <Avatar name={v.customer.name} />
                          {v.customer.name}
                        </button>
                      </td>
                      <td>{v.appliance_type}</td>
                      <td>{v.appointment?.time || '—'}</td>
                      <td>
                        <BookingStatus visit={v} />
                      </td>
                      <td>
                        <button
                          className="link"
                          aria-label={'Open ' + v.customer.name}
                          onClick={() => open(v.id)}
                        >
                          <ChevronRight size={16} />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty>{rows.length ? 'No matching visits' : 'No visits for this service date'}</Empty>
          )}
          <footer>
            {shown.length} of {rows.length} visits ·{' '}
            {rows.filter((v) => v.booking_status === 'cancelled').length} cancelled · {moved.size}{' '}
            rescheduled · {s.reschedule_requested} change requests
          </footer>
        </article>
        <div className="stack">
          <article className="capacity">
            <div className="bar">
              <h2>Technician capacity</h2>
              <button className="link" aria-label="View schedule" onClick={() => go(2)}>
                <ArrowRight size={18} />
              </button>
            </div>
            <p>
              <strong>{s.available_slots}</strong> of {s.total_capacity} slots available
            </p>
            {techs.map((t) => {
              const used = s.appointments.filter((a) => a.technician_name === t.name).length
              return (
                <div key={t.id} className="usage">
                  <div>
                    {t.name}
                    <span>
                      {used} / {slots.length} booked
                    </span>
                  </div>
                  <div>
                    {slots.map((slot, i) => (
                      <i key={slot.id} className={i < used ? 'filled' : ''} />
                    ))}
                  </div>
                </div>
              )
            })}
          </article>
          <button className="reviewLink" onClick={() => go(3)}>
            <Users size={18} />
            Human review <b>{s.human_review_cases}</b>
            <ChevronRight size={15} />
          </button>
          <ActivityList {...props} compact />
        </div>
      </div>
    </>
  )
}

export function Schedule({ techs, slots, rows, open, summary }) {
  return (
    <article>
      <div className="bar">
        <h2>Daily assignments</h2>
        {summary.available_slots} available · IST
      </div>
      {techs.map((t) => (
        <section className="tech" key={t.id}>
          <h3>
            <Wrench size={16} />
            {t.name}
          </h3>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {slots.map((slot) => {
              const v = rows.find(
                (r) =>
                  r.appointment?.technician_name === t.name && r.appointment.slot_id === slot.id,
              )
              const window = slot.start_time.slice(0, 5) + ' – ' + slot.end_time.slice(0, 5)
              return v ? (
                <button className="slot" key={slot.id} onClick={() => open(v.id)}>
                  <small>
                    {window} · {v.appointment.assignment_status}
                  </small>
                  <b>{v.customer.name}</b>
                  {v.appliance_type}
                  {v.promoted && ' · Promoted'}
                  <BookingStatus visit={v} />
                  <small>{v.appointment.decision_reason}</small>
                </button>
              ) : (
                <div key={slot.id} className="slot free">
                  <small>{window}</small>Available
                </div>
              )
            })}
          </div>
        </section>
      ))}
      {!techs.length && <Empty>No active technicians</Empty>}
    </article>
  )
}

export function ActivityList({ turns, rows, open, go, compact }) {
  return (
    <article>
      <div className="bar">
        <h2>{compact ? 'Recent activity' : 'Workflow history'}</h2>
        {compact ? (
          <button className="link" onClick={() => go(4)}>
            View all
          </button>
        ) : (
          <button onClick={() => go(1)}>Try scenarios</button>
        )}
      </div>
      {!turns.length && <Empty>No workflow activity yet</Empty>}
      {turns.slice(0, compact ? 4 : undefined).map(({ state: s, timestamp, customer }) => (
        <button className="event" key={s.event_id} onClick={() => open(s.visit_id)}>
          <AudioLines size={17} />
          <div>
            {rows.find((r) => r.id === s.visit_id)?.customer.name} ·{' '}
            {label(s.action || s.next_action)}
            <small>
              {s.nodes.join(' → ')}
              {!compact && ' · ' + (customer ? customer + ' · ' : '') + s.message}
            </small>
          </div>
          <small>{timestampIST(timestamp)}</small>
        </button>
      ))}
    </article>
  )
}

export function Reviews({ turns, rows, open }) {
  const cases = turns.filter((t) => t.state.human_handoff)
  return (
    <article>
      <div className="bar">
        <h2>Flagged conversations</h2>
        {cases.length} cases
      </div>
      {!cases.length && <Empty>No handoffs for this date</Empty>}
      {cases.map(({ state: s, urgency, customer }) => {
        const visit = rows.find((v) => v.id === s.visit_id)
        return (
          <section className="tech" key={s.event_id}>
            <div className="flex flex-wrap items-center gap-3">
              <b>
                {visit.customer.name} · Visit #{s.visit_id}
              </b>
              <Badge value={s.stage} />
              <span>Urgency · {urgency || visit.urgency || 'Unspecified'}</span>
            </div>
            <p className="my-3">{s.handoff_reason || s.reason}</p>
            <small>
              {customer} · {timestampIST(s.handoff_at)}
            </small>
            <button className="mt-3" onClick={() => open(s.visit_id)}>
              <PhoneCall size={15} />
              View conversation
            </button>
          </section>
        )
      })}
    </article>
  )
}
