import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import type { JellyEngine } from '../engine/JellyEngine';
import { EXPRESSIONS, type JellyExpressionId } from '../expressions/states';
import {
  saveJellySettings,
  type JellyQualityOptions,
  type JellyThemeId,
  type JellyThemePalette,
} from '../model/themes';
import { attachFloatingDock, type FloatingDockController } from './floatingDock';
import { JellyFallback } from './JellyFallback';
import { SpeechBubble } from './SpeechBubble';
import './JellyAvatar.css';

export interface JellyAvatarHandle {
  poke: () => void;
  twirl: () => void;
  resetDockPosition: () => void;
  setQuality: (opts: Partial<JellyQualityOptions>) => void;
}

export interface JellyAvatarProps {
  /** Current 18-state expression. */
  state?: JellyExpressionId;
  /** Active color theme (only current theme is computed). */
  theme?: JellyThemeId | JellyThemePalette;
  /** Graphics/memory tuning options controllable per customer desktop. */
  quality?: Partial<JellyQualityOptions>;
  /** Sculpt clay inspection shader toggle. */
  clayMode?: boolean;
  /** Floating animation speed multiplier (default 1.0). */
  floatSpeed?: number;
  /** Squash/bounce intensity multiplier (default 1.0). */
  jellyBounce?: number;
  /** Follow cursor with eyes & subtle head turn (default true). */
  cursorTracking?: boolean;
  /** Pause animation loop (e.g., when hidden/minimized). */
  paused?: boolean;
  /** Widget diameter/size in px (default 240). */
  size?: number;
  /** 'floating' enables fixed corner dock + drag + click-through; 'embedded' renders inline. */
  mode?: 'floating' | 'embedded';
  /** 'widget' gives extra framing headroom (z=5.4); 'stage' zooms slightly closer (z=4.85). */
  cameraMode?: 'widget' | 'stage';
  /** Optional plain-HTML speech bubble message. */
  message?: string;
  /** Optional speech bubble header title. */
  title?: string;
  /** Auto-hide speech bubble ms (default 6000; 0 keeps open). */
  autoHideMs?: number;
  /** Allow toggling between compact/expanded size via corner button. */
  resizable?: boolean;
  expandedSize?: number;
  /** Persist dock drag offset / theme / quality in localStorage when true. */
  persistSettings?: boolean;
  storageKey?: string;
  initialDockOffset?: { x: number; y: number };
  /** Force static SVG fallback instead of WebGL. */
  preferStatic?: boolean;
  /** Optional Tauri / host hook when pointer enters or leaves Jelly's 3D silhouette. */
  onHitTestChange?: (overJelly: boolean) => void;
  onPoke?: () => void;
  onTwirl?: () => void;
  onDismissMessage?: () => void;
  className?: string;
  style?: CSSProperties;
}

export const JellyAvatar = forwardRef<JellyAvatarHandle, JellyAvatarProps>(function JellyAvatar(
  {
    state = 'happy',
    theme = 'lavender',
    quality,
    clayMode = false,
    floatSpeed = 1.0,
    jellyBounce = 1.0,
    cursorTracking = true,
    paused = false,
    size = 240,
    mode = 'floating',
    cameraMode = 'widget',
    message,
    title = 'Jelly Copilot',
    autoHideMs = 6000,
    resizable = false,
    expandedSize = 280,
    persistSettings = false,
    storageKey,
    initialDockOffset,
    preferStatic = false,
    onHitTestChange,
    onPoke,
    onTwirl,
    onDismissMessage,
    className = '',
    style,
  },
  ref,
) {
  const shellRef = useRef<HTMLDivElement | null>(null);
  const canvasHostRef = useRef<HTMLDivElement | null>(null);
  const bubbleWrapRef = useRef<HTMLDivElement | null>(null);
  const resizeBtnRef = useRef<HTMLButtonElement | null>(null);
  const engineRef = useRef<JellyEngine | null>(null);
  const dockRef = useRef<FloatingDockController | null>(null);

  const [expanded, setExpanded] = useState(false);
  const [webglFailed, setWebglFailed] = useState(preferStatic);
  const [activityTick, setActivityTick] = useState(0);

  // Keep latest callbacks in refs so engine initialization does not re-run on prop changes
  const callbacksRef = useRef({ onPoke, onTwirl, onHitTestChange });
  callbacksRef.current = { onPoke, onTwirl, onHitTestChange };

  const activeSize = resizable && expanded ? expandedSize : size;

  const stateLabel = useMemo(
    () => EXPRESSIONS.find((e) => e.id === state)?.label ?? state,
    [state],
  );

  useEffect(() => {
    setWebglFailed(preferStatic);
  }, [preferStatic]);

  // Lazy-load Three.js engine only when WebGL is enabled
  useEffect(() => {
    if (preferStatic) return;
    const hostEl = canvasHostRef.current;
    const shellEl = shellRef.current;
    if (!hostEl || !shellEl) return;

    let cancelled = false;

    (async () => {
      try {
        const mod = await import('../engine/JellyEngine');
        if (cancelled) return;

        if (!mod.isWebGLAvailable()) {
          setWebglFailed(true);
          return;
        }

        const engine = new mod.JellyEngine(hostEl, {
          initialState: state,
          theme,
          quality,
          clayMode,
          floatSpeed,
          jellyBounce,
          cursorTracking,
          cameraMode,
          persistSettings,
          storageKey,
          onContextLost: () => setWebglFailed(true),
          onPoke: () => {
            setActivityTick((n) => n + 1);
            callbacksRef.current.onPoke?.();
          },
          onTwirl: () => {
            setActivityTick((n) => n + 1);
            callbacksRef.current.onTwirl?.();
          },
        });

        if (cancelled) {
          engine.dispose();
          return;
        }

        engine.setPaused(paused);
        engineRef.current = engine;

        if (mode === 'floating') {
          const interactiveEls: HTMLElement[] = [];
          if (bubbleWrapRef.current) interactiveEls.push(bubbleWrapRef.current);
          if (resizeBtnRef.current) interactiveEls.push(resizeBtnRef.current);

          dockRef.current = attachFloatingDock({
            shellEl,
            canvasHostEl: hostEl,
            engine,
            interactiveEls,
            initialOffset: initialDockOffset,
            onPositionChange: (offset) => {
              if (persistSettings) {
                saveJellySettings({ dockOffset: offset }, storageKey);
              }
            },
            onHitTestChange: (over) => callbacksRef.current.onHitTestChange?.(over),
          });
        }
      } catch {
        if (!cancelled) {
          setWebglFailed(true);
        }
      }
    })();

    return () => {
      cancelled = true;
      dockRef.current?.dispose();
      dockRef.current = null;
      engineRef.current?.dispose();
      engineRef.current = null;
    };
    // Intentionally initialize once per mount / mode / preferStatic change
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, preferStatic]);

  useEffect(() => {
    engineRef.current?.setState(state);
  }, [state]);

  useEffect(() => {
    engineRef.current?.setTheme(theme);
  }, [theme]);

  useEffect(() => {
    if (quality) engineRef.current?.setQuality(quality);
  }, [quality]);

  useEffect(() => {
    engineRef.current?.setClayMode(clayMode);
  }, [clayMode]);

  useEffect(() => {
    engineRef.current?.setPhysics({ floatSpeed, jellyBounce, cursorTracking });
  }, [floatSpeed, jellyBounce, cursorTracking]);

  useEffect(() => {
    engineRef.current?.setPaused(paused);
  }, [paused]);

  useEffect(() => {
    engineRef.current?.setCameraMode(cameraMode);
  }, [cameraMode]);

  useEffect(() => {
    const t = window.setTimeout(() => {
      engineRef.current?.resize();
      dockRef.current?.clampToViewport();
    }, 300);
    return () => window.clearTimeout(t);
  }, [activeSize]);

  // Pointer support when used in embedded (non-floating) mode
  useEffect(() => {
    if (mode !== 'embedded' || webglFailed) return;
    const hostEl = canvasHostRef.current;
    if (!hostEl) return;

    let down = { x: 0, y: 0 };
    const onMove = (e: PointerEvent) => {
      const r = hostEl.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) return;
      engineRef.current?.setLookTarget(
        (e.clientX - r.left - r.width / 2) / 400,
        (r.top + r.height / 2 - e.clientY) / 400,
      );
    };
    const onDown = (e: PointerEvent) => {
      down = { x: e.clientX, y: e.clientY };
    };
    const onUp = (e: PointerEvent) => {
      if (Math.hypot(e.clientX - down.x, e.clientY - down.y) > 8) return;
      if (engineRef.current?.hitTest(e.clientX, e.clientY)) {
        engineRef.current.poke();
      }
    };
    const onDblClick = (e: MouseEvent) => {
      if (engineRef.current?.hitTest(e.clientX, e.clientY)) {
        engineRef.current.twirl();
      }
    };

    window.addEventListener('pointermove', onMove);
    hostEl.addEventListener('pointerdown', onDown);
    hostEl.addEventListener('pointerup', onUp);
    hostEl.addEventListener('dblclick', onDblClick);

    return () => {
      window.removeEventListener('pointermove', onMove);
      hostEl.removeEventListener('pointerdown', onDown);
      hostEl.removeEventListener('pointerup', onUp);
      hostEl.removeEventListener('dblclick', onDblClick);
    };
  }, [mode, webglFailed]);

  useImperativeHandle(
    ref,
    () => ({
      poke: () => engineRef.current?.poke(),
      twirl: () => engineRef.current?.twirl(),
      resetDockPosition: () => dockRef.current?.resetPosition(),
      setQuality: (opts) => engineRef.current?.setQuality(opts),
    }),
    [],
  );

  return (
    <div
      ref={shellRef}
      className={`jelly-dock ${mode === 'floating' ? 'jelly-dock--floating' : ''} ${className}`.trim()}
      style={style}
    >
      <div ref={bubbleWrapRef}>
        <SpeechBubble
          title={title}
          stateLabel={stateLabel}
          message={message}
          state={state}
          autoHideMs={autoHideMs}
          activityTick={activityTick}
          onDismiss={onDismissMessage}
        />
      </div>

      <div
        className={`jelly-dock__stage ${mode === 'embedded' ? 'jelly-dock__stage--interactive' : ''}`}
        style={{ width: activeSize, height: activeSize }}
      >
        {resizable && (
          <button
            ref={resizeBtnRef}
            type="button"
            className="jelly-dock__resize-btn"
            onClick={() => setExpanded((v) => !v)}
            title={expanded ? 'Compact widget' : 'Expand widget'}
            aria-label={expanded ? 'Compact widget' : 'Expand widget'}
          >
            ⤢
          </button>
        )}

        {webglFailed ? (
          <JellyFallback
            state={state}
            theme={theme}
            size={activeSize}
            onClick={() => {
              setActivityTick((n) => n + 1);
              callbacksRef.current.onPoke?.();
            }}
          />
        ) : (
          <div ref={canvasHostRef} className="jelly-dock__canvas-host" />
        )}
      </div>
    </div>
  );
});
