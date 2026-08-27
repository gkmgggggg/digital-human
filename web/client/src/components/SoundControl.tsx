interface SoundControlProps {
  volume: number
  onChange: (volume: number) => void
  onToggleMute: () => void
}

/** 数字人输出音量。琥珀色对应合成与播放通路。 */
export function SoundControl({ volume, onChange, onToggleMute }: SoundControlProps) {
  const percent = Math.round(volume * 100)
  const muted = percent === 0

  return (
    <div className="sound-control panel relative flex h-11 min-w-0 items-center gap-2 rounded-sm px-2.5">
      <span className="etched pointer-events-none absolute -top-2 left-2.5 bg-chassis px-1.5">
        output
      </span>

      <button
        type="button"
        onClick={onToggleMute}
        aria-label={muted ? '恢复声音' : '静音'}
        aria-pressed={muted}
        title={muted ? '恢复声音' : '静音'}
        className="grid h-7 w-7 shrink-0 place-items-center rounded-sm text-out outline-none transition-colors hover:bg-out/10 focus-visible:ring-1 focus-visible:ring-out"
      >
        <SpeakerGlyph muted={muted} />
      </button>

      <input
        type="range"
        min="0"
        max="100"
        step="1"
        value={percent}
        onChange={(event) => onChange(Number(event.currentTarget.value) / 100)}
        aria-label="数字人输出音量"
        aria-valuetext={muted ? '已静音' : `${percent}%`}
        className="sound-range min-w-12 flex-1"
        style={{ '--sound-level': `${percent}%` } as React.CSSProperties}
      />

      <output
        aria-hidden
        className="tabular w-7 shrink-0 text-right text-[9px] text-ink-faint"
      >
        {percent}
      </output>
    </div>
  )
}

function SpeakerGlyph({ muted }: { muted: boolean }) {
  return (
    <svg width="17" height="17" viewBox="0 0 20 20" fill="none" aria-hidden>
      <path
        d="M3.5 8h3l4-3.2v10.4l-4-3.2h-3V8Z"
        stroke="currentColor"
        strokeWidth="1.35"
        strokeLinejoin="round"
      />
      {muted ? (
        <path d="m13.2 8 3.4 4m0-4-3.4 4" stroke="currentColor" strokeWidth="1.35" />
      ) : (
        <path
          d="M13.2 7.1a4.2 4.2 0 0 1 0 5.8M15.3 5.2a6.8 6.8 0 0 1 0 9.6"
          stroke="currentColor"
          strokeWidth="1.35"
          strokeLinecap="round"
        />
      )}
    </svg>
  )
}
