import { useId } from 'react'
import * as CheckboxPrimitive from '@radix-ui/react-checkbox'
import { Check } from 'lucide-react'

export function Checkbox({ label, checked, onCheckedChange }: {
  label: string
  checked: boolean
  onCheckedChange: (checked: boolean) => void
}) {
  const id = useId()
  return <label className={`check-field ${checked ? 'is-checked' : ''}`} htmlFor={id}>
    <CheckboxPrimitive.Root id={id} className="check-control" checked={checked}
      onCheckedChange={(next) => onCheckedChange(next === true)}>
      <CheckboxPrimitive.Indicator className="check-indicator"><Check aria-hidden /></CheckboxPrimitive.Indicator>
    </CheckboxPrimitive.Root>
    <span>{label}</span>
  </label>
}
