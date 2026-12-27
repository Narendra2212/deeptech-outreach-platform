import type { JellyEngine } from '../engine/JellyEngine';

export interface FloatingDockOptions {
  shellEl: HTMLElement;
  canvasHostEl: HTMLElement;
  engine: JellyEngine;
  /** Elements inside the dock that should keep normal pointer interaction (e.g. speech bubble, buttons). */
  interactiveEls?: HTMLElement[];
  /** Optional saved offset to restore dock position. */
  initialOffset?: { x: number; y: number };
  /** Called when drag ends with the clamped offset (for saving state). */
  onPositionChange?: (offset: { x: number; y: number }) => void;
  /** Called when Jelly is poked via tap/click. */
  onPoke?: () => void;
  /** Called when pointer enters/leaves Jelly's 3D silhouette (useful for Tauri window passthrough). */
  onHitTestChange?: (overJelly: boolean) => void;
  /** Minimum viewport margin in px when clamping dock position. */
  margin?: number;
}

export interface FloatingDockController {
  clampToViewport: () => void;
  resetPosition: () => void;
  getOffset: () => { x: number; y: number };
  dispose: () => void;
}

/**
 * Attaches drag, viewport clamping, touch handling, eye cursor tracking,
 * and pixel-accurate 3D click-through to a floating Jelly dock.
 */
export function attachFloatingDock(options: FloatingDockOptions): FloatingDockController {
  const {
    shellEl,
    canvasHostEl,
    engine,
    interactiveEls = [],
    initialOffset,
    onPositionChange,
    onPoke,
    onHitTestChange,
    margin = 8,
  } = options;

  let x = initialOffset?.x ?? 0;
  let y = initialOffset?.y ?? 0;
  let drag: { px: number; py: number; startX: number; startY: number; moved: boolean } | null = null;
  let swallowNextClick = false;
  let lastOverJelly = false;
  let disposed = false;

  const isInsideInteractive = (target: EventTarget | null): boolean => {
    if (!(target instanceof Node)) return false;
    return interactiveEls.some((el) => el.contains(target));
  };

  const isOverJelly = (clientX: number, clientY: number, target: EventTarget | null): boolean => {
    if (isInsideInteractive(target)) return false;
    return engine.hitTest(clientX, clientY);
  };

  const applyTransform = () => {
    shellEl.style.transform = `translate(${x}px, ${y}px)`;
  };

  const moveTo = (nx: number, ny: number) => {
    const r = shellEl.getBoundingClientRect();
    x += Math.min(Math.max(nx - x, margin - r.left), window.innerWidth - margin - r.right);
    y += Math.min(Math.max(ny - y, margin - r.top), window.innerHeight - margin - r.bottom);
    applyTransform();
  };

  const updateLookTarget = (clientX: number, clientY: number) => {
    const r = canvasHostEl.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    const nx = (clientX - r.left - r.width / 2) / 400;
    const ny = (r.top + r.height / 2 - clientY) / 400;
    engine.setLookTarget(nx, ny);
  };

  const onPointerDown = (e: PointerEvent) => {
    if (disposed) return;
    swallowNextClick = false;
    if (!isOverJelly(e.clientX, e.clientY, e.target)) return;
    e.preventDefault();
    e.stopPropagation();
    swallowNextClick = true;
    drag = { px: e.clientX, py: e.clientY, startX: x, startY: y, moved: false };
    document.body.style.cursor = 'grabbing';
  };

  const onTouchStart = (e: TouchEvent) => {
    if (disposed || e.touches.length === 0) return;
    const touch = e.touches[0];
    if (isOverJelly(touch.clientX, touch.clientY, e.target)) {
      e.preventDefault();
    }
  };

  const onPointerMove = (e: PointerEvent) => {
    if (disposed) return;
    updateLookTarget(e.clientX, e.clientY);

    if (drag) {
      const dx = e.clientX - drag.px;
      const dy = e.clientY - drag.py;
      if (Math.hypot(dx, dy) > 6) drag.moved = true;
      if (drag.moved) moveTo(drag.startX + dx, drag.startY + dy);
      return;
    }

    const over = isOverJelly(e.clientX, e.clientY, e.target);
    if (over !== lastOverJelly) {
      lastOverJelly = over;
      onHitTestChange?.(over);
    }
    document.body.style.cursor = over ? 'grab' : '';
  };

  const onPointerUp = () => {
    if (disposed || !drag) return;
    const wasMoved = drag.moved;
    drag = null;
    document.body.style.cursor = lastOverJelly ? 'grab' : '';

    if (wasMoved) {
      onPositionChange?.({ x, y });
    } else {
      engine.poke();
      onPoke?.();
    }
  };

  const onPointerCancel = () => {
    drag = null;
    document.body.style.cursor = '';
  };

  const onClickCapture = (e: MouseEvent) => {
    if (swallowNextClick) {
      e.stopPropagation();
      e.preventDefault();
      swallowNextClick = false;
    }
  };

  const onDblClick = (e: MouseEvent) => {
    if (disposed) return;
    if (isOverJelly(e.clientX, e.clientY, e.target)) {
      engine.twirl();
    }
  };

  const onResize = () => {
    if (!disposed) moveTo(x, y);
  };

  if (initialOffset && (initialOffset.x !== 0 || initialOffset.y !== 0)) {
    applyTransform();
    moveTo(x, y);
  }

  window.addEventListener('pointerdown', onPointerDown, true);
  window.addEventListener('touchstart', onTouchStart, { capture: true, passive: false });
  window.addEventListener('pointermove', onPointerMove);
  window.addEventListener('pointerup', onPointerUp);
  window.addEventListener('pointercancel', onPointerCancel);
  window.addEventListener('click', onClickCapture, true);
  window.addEventListener('dblclick', onDblClick);
  window.addEventListener('resize', onResize);

  return {
    clampToViewport() {
      moveTo(x, y);
    },
    resetPosition() {
      x = 0;
      y = 0;
      applyTransform();
      onPositionChange?.({ x: 0, y: 0 });
    },
    getOffset() {
      return { x, y };
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      document.body.style.cursor = '';
      window.removeEventListener('pointerdown', onPointerDown, true);
      window.removeEventListener('touchstart', onTouchStart, true);
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', onPointerUp);
      window.removeEventListener('pointercancel', onPointerCancel);
      window.removeEventListener('click', onClickCapture, true);
      window.removeEventListener('dblclick', onDblClick);
      window.removeEventListener('resize', onResize);
    },
  };
}
