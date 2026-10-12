import type { UseQueryResult } from '@tanstack/react-query'
import type { ResourceItem } from '@/api'
import { Select, type SelectOption } from '@/components/ui'

/** Resource IDs stay separate from the UI-only clear option. */
export function DebugResourceSelect({ kind, value, query, onValueChange }: {
  kind: 'avatar' | 'voice'
  value: string
  query: Pick<UseQueryResult<ResourceItem[]>, 'data' | 'isPending' | 'isError'>
  onValueChange: (id: string) => void
}) {
  const label = kind === 'avatar' ? '形象' : '音色'
  const items = query.data ?? []
  const options: SelectOption<string>[] = items.map((item) => ({
    value: `resource:${item.id}`,
    label: item.name,
    description: kind === 'avatar'
      ? `${item.id} · ${item.renderBackend === 'flashhead' ? 'SoulX-FlashHead Lite' : 'MuseTalk'}`
      : item.id,
  }))
  if (items.length) options.unshift({ value: 'clear', label: `清除${label}选择` })
  const placeholder = query.isPending ? `正在加载${label}…`
    : query.isError ? `${label}加载失败`
      : !items.length ? `暂无可用${label}` : `请选择${label}`

  return <Select
    label={label}
    value={value ? `resource:${value}` : ''}
    options={options}
    placeholder={placeholder}
    disabled={query.isPending || query.isError || !items.length}
    onValueChange={(next) => onValueChange(next === 'clear' ? '' : next.slice('resource:'.length))}
  />
}
