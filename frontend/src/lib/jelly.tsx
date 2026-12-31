import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { Sparkles } from 'lucide-react';
import {
  EXPRESSIONS,
  JellyAvatar,
  QUALITY_PRESETS,
  type JellyAvatarHandle,
  type JellyExpressionId,
} from '@/features/jelly';
import { JellyChatDrawer, type JellyPageContext } from '@/features/jelly/ui/JellyChatDrawer';
import { useAuth } from './auth';
import { useTheme } from './theme';

interface JellyContextValue {
  expression: JellyExpressionId;
  message: string | undefined;
  drawerOpen: boolean;
  pageContext: JellyPageContext | null;
  setExpression: (expr: JellyExpressionId, message?: string) => void;
  clearMessage: () => void;
  openDrawer: (prefillPrompt?: string) => void;
  closeDrawer: () => void;
  toggleDrawer: () => void;
  setPageContext: (ctx: JellyPageContext | null) => void;
  poke: () => void;
  twirl: () => void;
  expressions: typeof EXPRESSIONS;
}

const JellyContext = createContext<JellyContextValue | null>(null);

export function JellyProvider({ children }: { children: ReactNode }) {
  const [expression, setExpressionState] = useState<JellyExpressionId>('happy');
  const [message, setMessage] = useState<string | undefined>(undefined);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);
  const [pageContext, setPageContextState] = useState<JellyPageContext | null>(null);
  const jellyRef = useRef<JellyAvatarHandle | null>(null);

  const setExpression = useCallback((expr: JellyExpressionId, msg?: string) => {
    setExpressionState(expr);
    if (msg !== undefined) setMessage(msg);
  }, []);

  const clearMessage = useCallback(() => setMessage(undefined), []);
  const openDrawer = useCallback((prefillPrompt?: string) => {
    if (prefillPrompt) setPendingPrompt(prefillPrompt);
    setDrawerOpen(true);
  }, []);
  const closeDrawer = useCallback(() => setDrawerOpen(false), []);
  const toggleDrawer = useCallback(() => setDrawerOpen((prev) => !prev), []);
  const setPageContext = useCallback((ctx: JellyPageContext | null) => {
    setPageContextState(ctx);
  }, []);
  const poke = useCallback(() => jellyRef.current?.poke(), []);
  const twirl = useCallback(() => jellyRef.current?.twirl(), []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'j' && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        setDrawerOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  return (
    <JellyContext.Provider
      value={{
        expression,
        message,
        drawerOpen,
        pageContext,
        setExpression,
        clearMessage,
        openDrawer,
        closeDrawer,
        toggleDrawer,
        setPageContext,
        poke,
        twirl,
        expressions: EXPRESSIONS,
      }}
    >
      {children}
      <JellyFloatingCompanion
        jellyRef={jellyRef}
        expression={expression}
        message={message}
        drawerOpen={drawerOpen}
        pageContext={pageContext}
        pendingPrompt={pendingPrompt}
        onConsumedPrompt={() => setPendingPrompt(null)}
        onOpenDrawer={() => setDrawerOpen(true)}
        onCloseDrawer={closeDrawer}
        onDismiss={clearMessage}
        onJellySignal={setExpression}
      />
    </JellyContext.Provider>
  );
}

function JellyFloatingCompanion({
  jellyRef,
  expression,
  message,
  drawerOpen,
  pageContext,
  pendingPrompt,
  onConsumedPrompt,
  onOpenDrawer,
  onCloseDrawer,
  onDismiss,
  onJellySignal,
}: {
  jellyRef: React.RefObject<JellyAvatarHandle | null>;
  expression: JellyExpressionId;
  message: string | undefined;
  drawerOpen: boolean;
  pageContext: JellyPageContext | null;
  pendingPrompt: string | null;
  onConsumedPrompt: () => void;
  onOpenDrawer: () => void;
  onCloseDrawer: () => void;
  onDismiss: () => void;
  onJellySignal: (expr: JellyExpressionId, msg?: string) => void;
}) {
  const { palette } = useTheme();
  const { user } = useAuth();

  return (
    <>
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
        onPoke={user ? onOpenDrawer : undefined}
        onDismissMessage={onDismiss}
      />
      {user && !drawerOpen ? (
        <button
          type="button"
          onClick={onOpenDrawer}
          title="Open Jelly Workspace Copilot (Ctrl+J)"
          className="fixed bottom-4 right-4 z-40 flex items-center gap-1.5 rounded-full border border-[var(--border-strong)] bg-[var(--surface)]/95 px-3 py-1.5 text-xs font-semibold text-[var(--ink)] shadow-lg backdrop-blur transition-transform hover:scale-[1.03] active:scale-[0.98] cursor-pointer"
        >
          <Sparkles className="h-3.5 w-3.5 text-[var(--accent)]" />
          <span>Ask Jelly</span>
          <kbd className="rounded bg-[var(--surface-subtle)] px-1 py-0.5 font-mono text-[10px] text-[var(--muted)]">
            ⌘J
          </kbd>
        </button>
      ) : null}
      {user ? (
        <JellyChatDrawer
          open={drawerOpen}
          onClose={onCloseDrawer}
          pageContext={pageContext}
          initialPrompt={pendingPrompt}
          onConsumedPrompt={onConsumedPrompt}
          onJellySignal={onJellySignal}
        />
      ) : null}
    </>
  );
}

export function useJelly(): JellyContextValue {
  const ctx = useContext(JellyContext);
  if (!ctx) throw new Error('useJelly must be used inside JellyProvider');
  return ctx;
}
