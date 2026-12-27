import type { JellyExpressionId } from '../expressions/states';
import { resolveTheme, type JellyThemeId, type JellyThemePalette } from '../model/themes';

export interface JellyFallbackProps {
  state: JellyExpressionId;
  theme: JellyThemeId | JellyThemePalette;
  size: number;
  onClick?: () => void;
}

/**
 * Lightweight static SVG fallback rendered automatically when WebGL is unavailable
 * or its GPU context is lost (e.g., restricted Tauri WebViews / software RDP).
 */
export function JellyFallback({ state, theme, size, onClick }: JellyFallbackProps) {
  const palette = resolveTheme(theme);
  const [apex, upper, mid, rim, cavity, tip] = palette.stops;
  const isSleeping = state === 'sleeping' || state === 'shy' || state === 'proud';
  const isAlert = state === 'alert' || state === 'surprised' || state === 'scared';

  return (
    <div
      className="jelly-fallback"
      style={{ width: size, height: size }}
      role="img"
      aria-label={`Jelly companion (${state})`}
      onClick={onClick}
    >
      <svg viewBox="0 0 200 200" width={size} height={size} className="jelly-fallback__svg">
        <defs>
          <radialGradient id={`jelly-bell-${palette.id}`} cx="45%" cy="32%" r="65%">
            <stop offset="0%" stopColor={apex} />
            <stop offset="40%" stopColor={upper} />
            <stop offset="75%" stopColor={mid} />
            <stop offset="100%" stopColor={rim} />
          </radialGradient>
          <linearGradient id={`jelly-tent-${palette.id}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={cavity} />
            <stop offset="55%" stopColor={mid} />
            <stop offset="100%" stopColor={tip} />
          </linearGradient>
        </defs>

        {/* Soft contact shadow */}
        <ellipse cx="100" cy="176" rx="52" ry="11" fill={cavity} opacity="0.22" />

        {/* Tentacles */}
        <g stroke={`url(#jelly-tent-${palette.id})`} strokeWidth="14" strokeLinecap="round" fill="none">
          <path d="M62 114 C52 136, 44 150, 48 160" />
          <path d="M84 118 C80 140, 76 154, 78 164" />
          <path d="M116 118 C120 140, 124 154, 122 164" />
          <path d="M138 114 C148 136, 156 150, 152 160" />
        </g>

        {/* Bell */}
        <path
          d="M36 98 C36 52, 66 28, 100 28 C134 28, 164 52, 164 98 C164 116, 146 122, 100 122 C54 122, 36 116, 36 98 Z"
          fill={`url(#jelly-bell-${palette.id})`}
          stroke={rim}
          strokeWidth="2"
        />

        {/* Cheeks */}
        <ellipse cx="62" cy="92" rx="11" ry="6.5" fill={`rgb(${palette.blushRgb})`} opacity="0.45" />
        <ellipse cx="138" cy="92" rx="11" ry="6.5" fill={`rgb(${palette.blushRgb})`} opacity="0.45" />

        {/* Eyes */}
        {isSleeping ? (
          <g stroke="#261248" strokeWidth="3.5" strokeLinecap="round" fill="none">
            <path d="M68 82 Q76 89 84 82" />
            <path d="M116 82 Q124 89 132 82" />
          </g>
        ) : (
          <g>
            <ellipse cx="76" cy="80" rx="8.5" ry={isAlert ? 10 : 9.5} fill="#261248" />
            <circle cx="73" cy="76" r="2.8" fill="#ffffff" />
            <ellipse cx="124" cy="80" rx="8.5" ry={isAlert ? 10 : 9.5} fill="#261248" />
            <circle cx="121" cy="76" r="2.8" fill="#ffffff" />
          </g>
        )}

        {/* Mouth */}
        <path
          d={
            state === 'happy' || state === 'alert'
              ? 'M91 93 Q100 105 109 93 Z'
              : 'M93 94 Q100 100 107 94'
          }
          fill={state === 'happy' || state === 'alert' ? '#261248' : 'none'}
          stroke="#261248"
          strokeWidth="3"
          strokeLinecap="round"
        />
      </svg>
    </div>
  );
}
