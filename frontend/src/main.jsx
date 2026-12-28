import { createRoot } from 'react-dom/client'
import { useState } from 'react'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import {
  AudioLines,
  LayoutDashboard,
  PhoneCall,
  CalendarDays,
  UserRoundSearch,
  Activity,
  RefreshCw,
  Calendar,
  ChevronRight,
  Headphones,
} from 'lucide-react'
import { loadDay, tomorrow, titleDate } from './api'
import { Overview, Schedule, Reviews, ActivityList } from './screens'
import Simulator from './Simulator'
import '@fontsource-variable/inter'
import './style.css'

const client = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
})
const pages = [
  ['Overview', LayoutDashboard, Overview],
  ['Call simulator', PhoneCall, Simulator],
  ['Schedule', CalendarDays, Schedule],
  ['Human review', UserRoundSearch, Reviews],
  ['Activity', Activity, ActivityList],
]

function App() {
  const [page, setPage] = useState(0)
  const [date, setDate] = useState(tomorrow)
  const [visit, select] = useState(null)
  const [busy, lock] = useState(false)
  const [name, , Screen] = pages[page]
  const query = useQuery({ queryKey: ['day', date], queryFn: () => loadDay(date) })
  function go(index) {
    setPage(index)
    window.scrollTo(0, 0)
  }
  function open(id) {
    select(id)
    go(1)
  }
  function changeDate(value) {
    if (value) {
      setDate(value)
      select(null)
    }
  }
  return (
    <div className="shell">
      <aside>
        <div className="brand">
          <span>
            <AudioLines size={24} />
          </span>
          Shramii
        </div>
        <small className="caption">Workspace</small>
        <nav>
          {pages.map(([title, Icon], i) => (
            <button
              key={title}
              disabled={busy}
              aria-current={page === i ? 'page' : undefined}
              onClick={() => go(i)}
            >
              <Icon size={18} />
              <span className="long">{title}</span>
              <span className="short">
                {['Overview', 'Calls', 'Schedule', 'Review', 'Activity'][i]}
              </span>
              {i === 3 && !!query.data?.summary.human_review_cases && (
                <b>{query.data.summary.human_review_cases}</b>
              )}
            </button>
          ))}
        </nav>
        <div className="identity">
          <Headphones size={20} />
          <div>
            Service desk<small>Text simulation · IST</small>
          </div>
        </div>
      </aside>
      <main>
        <header>
          <div className="flex items-center gap-3">
            <span className="crumb">Operations</span>
            <ChevronRight size={15} />
            {name}
          </div>
          <div className="flex items-center gap-4">
            <span className="health">
              <i className={query.isError ? 'bad' : query.isPending ? 'wait' : ''} />
              {query.isError ? 'Offline' : query.isPending ? 'Connecting' : 'Connected'}
            </span>
            <button
              className="icon"
              aria-label="Refresh records"
              disabled={busy || query.isFetching}
              onClick={() => client.invalidateQueries()}
            >
              <RefreshCw size={16} className={query.isFetching ? 'animate-spin' : ''} />
            </button>
          </div>
        </header>
        <section className="body">
          <div className="heading">
            <h1>{page === 0 ? 'Service overview' : name}</h1>
            <div className="flex flex-wrap items-center gap-2">
              {date !== tomorrow() && (
                <button disabled={busy} onClick={() => changeDate(tomorrow())}>
                  Tomorrow
                </button>
              )}
              <label className="date">
                <Calendar size={16} />
                {date === tomorrow() && 'Tomorrow · '}
                {titleDate(date)}
                <input
                  type="date"
                  aria-label="Service date"
                  value={date}
                  disabled={busy}
                  onChange={(e) => changeDate(e.target.value)}
                />
              </label>
              {page !== 1 && (
                <button className="primary" onClick={() => go(1)}>
                  <PhoneCall size={16} />
                  Simulate call
                </button>
              )}
            </div>
          </div>
          {query.isPending ? (
            <div className="empty" role="status">
              Loading service records…
            </div>
          ) : query.isError ? (
            <div className="notice" role="alert">
              Unable to load service records. Check Django and the databases.
              <button onClick={() => query.refetch()}>Retry</button>
            </div>
          ) : (
            <Screen key={date} {...query.data} {...{ date, open, visit, select, go, busy, lock }} />
          )}
        </section>
      </main>
    </div>
  )
}
createRoot(document.getElementById('root')).render(
  <QueryClientProvider client={client}>
    <App />
  </QueryClientProvider>,
)
