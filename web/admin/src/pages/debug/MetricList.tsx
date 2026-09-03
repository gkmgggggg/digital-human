import { formatMs } from './pcm'

export interface MetricSpec {
  key: string
  label: string
  hint?: string
}

/** 延迟测点。每个测点一块，块底细条给出相对最慢测点的占比。 */
export function MetricList({
  specs,
  metrics,
}: {
  specs: MetricSpec[]
  metrics: Record<string, number>
}) {
  const values = specs.map((spec) => metrics[spec.key]).filter((v): v is number => v !== undefined)
  const peak = Math.max(1, ...values)
  return (
    <div className={`metric-strip${values.length === 0 ? ' is-idle' : ''}`}>
      {specs.map((spec) => {
        const value = metrics[spec.key]
        return (
          <div key={spec.key} className={value === undefined ? 'is-pending' : ''}>
            <span>{spec.label}</span>
            {spec.hint ? <small>{spec.hint}</small> : null}
            <b>{formatMs(value)}</b>
            <div className="metric-bar">
              <span style={{ width: value === undefined ? 0 : `${(value / peak) * 100}%` }} />
            </div>
          </div>
        )
      })}
    </div>
  )
}
