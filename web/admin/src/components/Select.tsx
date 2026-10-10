import * as SelectPrimitive from '@radix-ui/react-select'
import { Check, ChevronDown, ChevronUp } from 'lucide-react'

export interface SelectOption<T extends string> {
  value: T
  label: string
  description?: string
  disabled?: boolean
}

/** Shared, controlled admin selector; Radix owns keyboard navigation and focus. */
export function Select<T extends string>({
  value,
  options,
  onValueChange,
  label,
  name,
  describedBy,
  disabled,
  placeholder,
  className = '',
}: {
  value: T
  options: readonly SelectOption<T>[]
  onValueChange: (value: T) => void
  label: string
  name?: string
  describedBy?: string
  disabled?: boolean
  placeholder?: string
  className?: string
}) {
  return <SelectPrimitive.Root
    value={value}
    name={name}
    disabled={disabled}
    onValueChange={(next) => {
      const option = options.find((item) => item.value === next)
      if (option) onValueChange(option.value)
    }}
  >
    <SelectPrimitive.Trigger
      className={`select-trigger ${className}`}
      aria-label={label}
      aria-describedby={describedBy}
    >
      <SelectPrimitive.Value placeholder={placeholder} />
      <SelectPrimitive.Icon className="select-chevron"><ChevronDown aria-hidden /></SelectPrimitive.Icon>
    </SelectPrimitive.Trigger>
    <SelectPrimitive.Portal>
      <SelectPrimitive.Content className="select-content" position="popper" sideOffset={6} collisionPadding={12}>
        <SelectPrimitive.ScrollUpButton className="select-scroll"><ChevronUp aria-hidden /></SelectPrimitive.ScrollUpButton>
        <SelectPrimitive.Viewport className="select-viewport">
          {options.map((option) => <SelectPrimitive.Item
            key={option.value}
            value={option.value}
            disabled={option.disabled}
            textValue={option.label}
            className="select-option"
          >
            <span className="select-option-copy">
              <SelectPrimitive.ItemText>{option.label}</SelectPrimitive.ItemText>
              {option.description ? <small>{option.description}</small> : null}
            </span>
            <SelectPrimitive.ItemIndicator className="select-check"><Check aria-hidden /></SelectPrimitive.ItemIndicator>
          </SelectPrimitive.Item>)}
        </SelectPrimitive.Viewport>
        <SelectPrimitive.ScrollDownButton className="select-scroll"><ChevronDown aria-hidden /></SelectPrimitive.ScrollDownButton>
      </SelectPrimitive.Content>
    </SelectPrimitive.Portal>
  </SelectPrimitive.Root>
}
