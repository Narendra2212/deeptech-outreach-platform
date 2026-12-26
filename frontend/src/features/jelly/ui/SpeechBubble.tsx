import { useEffect, useState } from 'react';
import type { JellyExpressionId } from '../expressions/states';

export interface SpeechBubbleProps {
  title?: string;
  stateLabel?: string;
  message?: string;
  state: JellyExpressionId;
  /** Auto-hide delay in ms (default 6000). Set to 0 to keep visible. */
  autoHideMs?: number;
  /** Bumps visibility timer (e.g. when Jelly is poked). */
  activityTick?: number;
  stickyStates?: readonly JellyExpressionId[];
  onDismiss?: () => void;
}

const DEFAULT_STICKY_STATES: readonly JellyExpressionId[] = ['alert', 'confused'];

/**
 * Plain HTML speech bubble rendered above Jelly (not 3D text) for crisp legibility.
 */
export function SpeechBubble({
  title = 'Jelly Copilot',
  stateLabel,
  message,
  state,
  autoHideMs = 6000,
  activityTick = 0,
  stickyStates = DEFAULT_STICKY_STATES,
  onDismiss,
}: SpeechBubbleProps) {
  const [quiet, setQuiet] = useState(false);

  useEffect(() => {
    if (!message) {
      setQuiet(true);
      return;
    }

    setQuiet(false);
    if (autoHideMs <= 0 || stickyStates.includes(state)) {
      return;
    }

    const timer = window.setTimeout(() => {
      setQuiet(true);
    }, autoHideMs);

    return () => window.clearTimeout(timer);
  }, [message, state, autoHideMs, activityTick, stickyStates]);

  if (!message) return null;

  return (
    <div
      className={`jelly-speech-bubble ${quiet ? 'is-quiet' : ''}`}
      role="status"
      aria-live="polite"
    >
      <div className="jelly-speech-bubble__header">
        <span className="jelly-speech-bubble__title">{title}</span>
        <div className="jelly-speech-bubble__actions">
          {stateLabel && <span className="jelly-speech-bubble__pill">{stateLabel}</span>}
          {onDismiss && (
            <button
              type="button"
              className="jelly-speech-bubble__close"
              onClick={onDismiss}
              aria-label="Dismiss message"
            >
              ×
            </button>
          )}
        </div>
      </div>
      <p className="jelly-speech-bubble__text">{message}</p>
    </div>
  );
}
