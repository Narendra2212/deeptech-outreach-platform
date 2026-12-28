import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from 'react';
import {
  EXPRESSIONS,
  JellyAvatar,
  QUALITY_PRESETS,
  type JellyAvatarHandle,
  type JellyExpressionId,
} from '@/features/jelly';
import { useTheme } from './theme';

interface JellyContextValue {
  expression: JellyExpressionId;
  message: string | undefined;
  setExpression: (expr: JellyExpressionId, message?: string) => void;
  clearMessage: () => void;
  poke: () => void;
  twirl: () => void;
  expressions: typeof EXPRESSIONS;
}

const JellyContext = createContext<JellyContextValue | null>(null);

export function JellyProvider({ children }: { children: ReactNode }) {
  const [expression, setExpressionState] = useState<JellyExpressionId>('happy');
  const [message, setMessage] = useState<string | undefined>(undefined);
  const jellyRef = useRef<JellyAvatarHandle | null>(null);

  const setExpression = useCallback((expr: JellyExpressionId, msg?: string) => {
    setExpressionState(expr);
    if (msg !== undefined) setMessage(msg);
  }, []);

  const clearMessage = useCallback(() => setMessage(undefined), []);
  const poke = useCallback(() => jellyRef.current?.poke(), []);
  const twirl = useCallback(() => jellyRef.current?.twirl(), []);

  return (
    <JellyContext.Provider
      value={{
        expression,
        message,
        setExpression,
        clearMessage,
        poke,
        twirl,
        expressions: EXPRESSIONS,
      }}
    >
      {children}
      <JellyFloatingCompanion jellyRef={jellyRef} expression={expression} message={message} onDismiss={clearMessage} />
    </JellyContext.Provider>
  );
}

function JellyFloatingCompanion({
  jellyRef,
  expression,
  message,
  onDismiss,
}: {
  jellyRef: React.RefObject<JellyAvatarHandle | null>;
  expression: JellyExpressionId;
  message: string | undefined;
  onDismiss: () => void;
}) {
  const { palette } = useTheme();

  return (
    <JellyAvatar
      ref={jellyRef}
      state={expression}
      theme={palette}
      quality={QUALITY_PRESETS.balanced}
      mode="floating"
      size={185}
      cursorTracking
      persistSettings
      message={message}
      onDismissMessage={onDismiss}
    />
  );
}

export function useJelly(): JellyContextValue {
  const ctx = useContext(JellyContext);
  if (!ctx) throw new Error('useJelly must be used inside JellyProvider');
  return ctx;
}
