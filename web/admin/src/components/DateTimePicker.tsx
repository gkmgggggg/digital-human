import { useId } from 'react'
import * as Popover from '@radix-ui/react-popover'
import { DayPicker } from '@daypicker/react'
import { zhCN } from '@daypicker/react/locale/zh-CN'
import { CalendarDays, ChevronDown, Clock } from 'lucide-react'

/** A local datetime value; callers serialize it to UTC when making requests. */
export function DateTimePicker({ label, value, onChange }: {
  label: string
  value: string
  onChange: (value: string) => void
}) {
  const id = useId()
  const selected = value ? new Date(value) : undefined
  const time = value ? value.slice(11, 16) : '00:00'
  const display = value.replace('T', ' ').replaceAll('-', '/')

  return <Popover.Root>
    <Popover.Trigger asChild>
      <button type="button" className={`datetime-trigger ${value ? 'has-value' : ''}`} aria-label={label} aria-describedby={`${id}-value`}>
        <CalendarDays aria-hidden />
        <span className="datetime-trigger-copy"><small>{label}</small><span id={`${id}-value`}>{display || '不限'}</span></span>
        <ChevronDown className="datetime-chevron" aria-hidden />
      </button>
    </Popover.Trigger>
    <Popover.Portal>
      <Popover.Content className="datetime-popover" align="start" sideOffset={6} collisionPadding={12}
        aria-labelledby={`${id}-title`} aria-describedby={`${id}-hint`}
        onOpenAutoFocus={(event) => event.preventDefault()}>
        <div className="datetime-heading"><h2 id={`${id}-title`}>{label}</h2><span>日期与时间</span></div>
        <div className="datetime-calendar"><DayPicker mode="single" required selected={selected} defaultMonth={selected} locale={zhCN}
          weekStartsOn={1} showOutsideDays fixedWeeks autoFocus
          labels={{ labelPrevious: () => '上个月', labelNext: () => '下个月' }}
          onSelect={(date) => {
            const day = [date.getFullYear(), pad(date.getMonth() + 1), pad(date.getDate())].join('-')
            onChange(`${day}T${time}`)
          }} /></div>
        <label className="datetime-time" htmlFor={`${id}-time`}>
          <span><Clock aria-hidden />时间</span>
          <input id={`${id}-time`} type="time" aria-label={`${label}的时分`} value={time}
            disabled={!selected} step={60} onChange={(event) => {
              if (selected && /^([01]\d|2[0-3]):[0-5]\d$/.test(event.target.value)) {
                onChange(`${value.slice(0, 10)}T${event.target.value}`)
              }
            }} />
        </label>
        <p className="datetime-hint" id={`${id}-hint`}>按浏览器本地时间筛选，选择后立即生效</p>
        <div className="datetime-actions">
          <Popover.Close asChild><button type="button" className="button button-ghost" disabled={!value} onClick={() => onChange('')}>清除</button></Popover.Close>
          <Popover.Close asChild><button type="button" className="button button-primary">确定</button></Popover.Close>
        </div>
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>
}

function pad(value: number) { return String(value).padStart(2, '0') }
