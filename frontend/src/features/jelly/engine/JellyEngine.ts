import * as THREE from 'three';
import { SpringValue } from './spring';
import {
  EXPRESSION_STATES,
  isValidExpression,
  type EyeMode,
  type JellyExpressionId,
  type MouthId,
  type PropId,
} from '../expressions/states';
import { createPropsModel, type JellyPropsController } from '../expressions/props';
import { createBellModel, type JellyBellController } from '../model/bell';
import { createBubblesModel, type JellyBubblesController } from '../model/bubbles';
import { createFaceModel, type EyeRig, type JellyFaceController } from '../model/face';
import { createContactShadowTexture, createSoftShaderUniforms, type SoftShaderUniforms } from '../model/materials';
import { createTentaclesRig, type TentacleRigController } from '../model/tentacles';
import {
  DEFAULT_JELLY_SETTINGS,
  QUALITY_PRESETS,
  resolveTheme,
  saveJellySettings,
  type JellyQualityOptions,
  type JellyQualityPreset,
  type JellyThemeId,
  type JellyThemePalette,
} from '../model/themes';

export interface JellyEngineOptions {
  initialState?: JellyExpressionId;
  theme?: JellyThemeId | JellyThemePalette;
  quality?: Partial<JellyQualityOptions>;
  clayMode?: boolean;
  floatSpeed?: number;
  jellyBounce?: number;
  cursorTracking?: boolean;
  /** 'widget' sets camera at z=5.4 so props/tentacles never clip; 'stage' sets z=4.85. */
  cameraMode?: 'widget' | 'stage';
  /** Auto-save theme/quality/physics changes to localStorage when true. */
  persistSettings?: boolean;
  storageKey?: string;
  /** Called if WebGL context is lost and cannot recover. */
  onContextLost?: () => void;
  /** Called when Jelly is clicked/poked. */
  onPoke?: () => void;
  /** Called when Jelly is double-clicked/twirled. */
  onTwirl?: () => void;
}

export interface JellyPhysicsOptions {
  floatSpeed?: number;
  jellyBounce?: number;
  cursorTracking?: boolean;
}

/**
 * Checks WebGL availability safely before creating the renderer (useful in Tauri / headless / RDP).
 */
export function isWebGLAvailable(): boolean {
  try {
    if (typeof window === 'undefined' || typeof document === 'undefined') return false;
    const canvas = document.createElement('canvas');
    return Boolean(
      window.WebGLRenderingContext &&
        (canvas.getContext('webgl2') || canvas.getContext('webgl') || canvas.getContext('experimental-webgl')),
    );
  } catch {
    return false;
  }
}

export class JellyEngine {
  private hostEl: HTMLElement;
  private state: JellyExpressionId;
  private activeTheme: JellyThemePalette;
  private quality: JellyQualityOptions;
  private clayMode: boolean;
  private floatSpeed: number;
  private jellyBounce: number;
  private cursorTracking: boolean;
  private cameraMode: 'widget' | 'stage';
  private persistSettings: boolean;
  private storageKey?: string;
  private onContextLostCb?: () => void;
  private onPokeCb?: () => void;
  private onTwirlCb?: () => void;

  private scene!: THREE.Scene;
  private camera!: THREE.PerspectiveCamera;
  private renderer!: THREE.WebGLRenderer;
  private root!: THREE.Group;
  private jellyBody!: THREE.Group;

  private keyLight!: THREE.DirectionalLight;
  private cavityLight!: THREE.PointLight;
  private contactShadow!: THREE.Mesh;
  private contactShadowGeo!: THREE.PlaneGeometry;
  private contactShadowMat!: THREE.MeshBasicMaterial;
  private contactShadowTex!: THREE.CanvasTexture;

  private softUniforms!: SoftShaderUniforms;
  private bell!: JellyBellController;
  private face!: JellyFaceController;
  private tentacles!: TentacleRigController;
  private bubbles!: JellyBubblesController;
  private props!: JellyPropsController;

  private s!: {
    bodyY: SpringValue;
    bodyRotX: SpringValue;
    bodyRotY: SpringValue;
    bodyRotZ: SpringValue;
    squashX: SpringValue;
    squashY: SpringValue;
    gazeX: SpringValue;
    gazeY: SpringValue;
    lOpen: SpringValue;
    rOpen: SpringValue;
    lChev: SpringValue;
    rChev: SpringValue;
    lHappy: SpringValue;
    rHappy: SpringValue;
    lSleep: SpringValue;
    rSleep: SpringValue;
    lidScale: SpringValue;
    browScale: SpringValue;
    lBrowRot: SpringValue;
    rBrowRot: SpringValue;
  };
  private mouthSprings!: Record<MouthId, SpringValue>;

  private lookTarget = { x: 0, y: 0 };
  private blinkTimer = 3.2;
  private pokeTimer = 0;
  private twirlAngle = 0;
  private elapsedTime = 0;
  private lastTimestamp = 0;
  private rafId: number | null = null;
  private paused = false;
  private disposed = false;

  private readonly raycaster = new THREE.Raycaster();
  private readonly pointer = new THREE.Vector2();
  private hitTargets: THREE.Object3D[] = [];
  private resizeObserver: ResizeObserver | null = null;
  private reducedMotionQuery: MediaQueryList | null = null;
  private readonly activePropsSet = new Set<PropId>();

  constructor(hostEl: HTMLElement, options: JellyEngineOptions = {}) {
    this.hostEl = hostEl;
    this.state = options.initialState && isValidExpression(options.initialState) ? options.initialState : 'happy';
    this.activeTheme = resolveTheme(options.theme ?? DEFAULT_JELLY_SETTINGS.theme);
    this.quality = {
      ...DEFAULT_JELLY_SETTINGS.quality,
      ...(options.quality ?? {}),
    };
    this.clayMode = options.clayMode ?? false;
    this.floatSpeed = options.floatSpeed ?? DEFAULT_JELLY_SETTINGS.floatSpeed;
    this.jellyBounce = options.jellyBounce ?? DEFAULT_JELLY_SETTINGS.jellyBounce;
    this.cursorTracking = options.cursorTracking ?? DEFAULT_JELLY_SETTINGS.cursorTracking;
    this.cameraMode = options.cameraMode ?? 'widget';
    this.persistSettings = options.persistSettings ?? false;
    this.storageKey = options.storageKey;
    this.onContextLostCb = options.onContextLost;
    this.onPokeCb = options.onPoke;
    this.onTwirlCb = options.onTwirl;

    if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
      this.reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
      if (this.reducedMotionQuery.matches && options.floatSpeed === undefined) {
        this.floatSpeed = 0.4;
      }
    }

    this.setupRenderer();
    this.setupLighting();
    this.buildModels();
    this.setupSprings();
    this.bindEvents();
    this.applyReducedMotionPreference();
    this.startLoop();
  }

  private setupRenderer(): void {
    this.scene = new THREE.Scene();
    const w = this.hostEl.clientWidth || 240;
    const h = this.hostEl.clientHeight || 240;

    this.camera = new THREE.PerspectiveCamera(34, w / h, 0.05, 50);
    this.camera.position.set(0.15, 0.35, this.cameraMode === 'widget' ? 5.4 : 4.85);

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      powerPreference: 'high-performance',
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, this.quality.maxPixelRatio));
    this.renderer.setSize(w, h);
    // Clean pastel look without dark grey tone-mapping compression
    this.renderer.toneMapping = THREE.NoToneMapping;
    this.renderer.shadowMap.enabled = this.quality.shadowMap;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.domElement.style.display = 'block';
    this.renderer.domElement.style.width = '100%';
    this.renderer.domElement.style.height = '100%';
    this.hostEl.appendChild(this.renderer.domElement);

    this.root = new THREE.Group();
    this.root.name = 'JellyCompanion';
    // Gentle signature tilt merged from upgrade
    this.root.rotation.z = 0.11;
    this.scene.add(this.root);

    this.jellyBody = new THREE.Group();
    this.root.add(this.jellyBody);
  }

  private setupLighting(): void {
    // 0.8x light intensities merged from soft vinyl shader upgrade
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0xd8c8ff, 1.05 * 0.8));

    this.keyLight = new THREE.DirectionalLight(0xfff8f2, 1.35 * 0.8);
    this.keyLight.position.set(2.8, 4.5, 4.2);
    this.keyLight.castShadow = this.quality.shadowMap;
    this.keyLight.shadow.mapSize.set(1024, 1024);
    this.keyLight.shadow.bias = -0.0005;
    this.scene.add(this.keyLight);

    const rimLight = new THREE.DirectionalLight(0xffe0f5, 0.9 * 0.8);
    rimLight.position.set(-3.2, 2.8, -3.2);
    this.scene.add(rimLight);

    const fillLight = new THREE.DirectionalLight(0xeef2ff, 0.55 * 0.8);
    fillLight.position.set(-2.4, 0.8, 3.6);
    this.scene.add(fillLight);

    this.cavityLight = new THREE.PointLight(this.activeTheme.cavityLight, 1.6 * 0.8, 3.2, 1.6);
    this.cavityLight.position.set(0, -0.22, 0.05);
    this.jellyBody.add(this.cavityLight);

    // Soft floor contact shadow stays visible regardless of shadowMap setting
    this.contactShadowTex = createContactShadowTexture();
    this.contactShadowGeo = new THREE.PlaneGeometry(2.5, 2.5);
    this.contactShadowMat = new THREE.MeshBasicMaterial({
      map: this.contactShadowTex,
      transparent: true,
      depthWrite: false,
    });
    this.contactShadow = new THREE.Mesh(this.contactShadowGeo, this.contactShadowMat);
    this.contactShadow.rotation.x = -Math.PI / 2;
    this.contactShadow.position.y = -1.28;
    this.scene.add(this.contactShadow);
  }

  private buildModels(): void {
    this.softUniforms = createSoftShaderUniforms(this.activeTheme);
    this.bell = createBellModel(
      this.activeTheme,
      this.softUniforms,
      this.quality.textureQuality,
      this.quality.shadowMap,
    );
    this.jellyBody.add(this.bell.mesh);

    this.face = createFaceModel(this.bell, this.activeTheme);
    this.jellyBody.add(this.face.group);

    this.tentacles = createTentaclesRig(
      this.jellyBody,
      this.activeTheme,
      this.softUniforms,
      this.quality.shadowMap,
    );

    this.bubbles = createBubblesModel(
      this.root,
      this.quality.bubbleMode,
      this.quality.showBubbles,
    );

    this.props = createPropsModel(this.jellyBody, this.bell);

    if (this.clayMode) {
      this.bell.setClayMode(true);
      this.tentacles.setClayMode(true, this.bell.clayMaterial);
    }

    this.hitTargets = [this.bell.mesh, ...this.tentacles.meshes];
  }

  private setupSprings(): void {
    this.s = {
      bodyY: new SpringValue(0.12, 130, 15),
      bodyRotX: new SpringValue(0, 120, 15),
      bodyRotY: new SpringValue(0, 120, 15),
      bodyRotZ: new SpringValue(0, 120, 15),
      squashX: new SpringValue(1, 200, 14),
      squashY: new SpringValue(1, 200, 14),
      gazeX: new SpringValue(0, 180, 18),
      gazeY: new SpringValue(0, 180, 18),
      lOpen: new SpringValue(1, 260, 22),
      rOpen: new SpringValue(1, 260, 22),
      lChev: new SpringValue(0.001, 260, 22),
      rChev: new SpringValue(0.001, 260, 22),
      lHappy: new SpringValue(0.001, 260, 22),
      rHappy: new SpringValue(0.001, 260, 22),
      lSleep: new SpringValue(0.001, 240, 20),
      rSleep: new SpringValue(0.001, 240, 20),
      lidScale: new SpringValue(0.001, 200, 18),
      browScale: new SpringValue(0.001, 200, 18),
      lBrowRot: new SpringValue(0, 180, 16),
      rBrowRot: new SpringValue(0, 180, 16),
    };

    const initialMouth = EXPRESSION_STATES[this.state].mouth;
    this.mouthSprings = {
      smileU: new SpringValue(initialMouth === 'smileU' ? 1 : 0.001, 240, 18),
      smileD: new SpringValue(initialMouth === 'smileD' ? 1 : 0.001, 240, 18),
      mouthO: new SpringValue(initialMouth === 'mouthO' ? 1 : 0.001, 240, 18),
      frownN: new SpringValue(initialMouth === 'frownN' ? 1 : 0.001, 240, 18),
    };
  }

  private readonly handleResize = (): void => {
    this.resize();
  };

  private readonly handleVisibilityChange = (): void => {
    if (document.hidden) {
      this.stopLoop();
    } else if (!this.paused && !this.disposed) {
      this.lastTimestamp = 0;
      this.startLoop();
    }
  };

  private readonly handleReducedMotionChange = (): void => {
    this.applyReducedMotionPreference();
  };

  private readonly handleContextLost = (e: Event): void => {
    e.preventDefault();
    this.stopLoop();
    this.onContextLostCb?.();
  };

  private readonly handleContextRestored = (): void => {
    if (!this.paused && !this.disposed) {
      this.lastTimestamp = 0;
      this.startLoop();
    }
  };

  private applyReducedMotionPreference(): void {
    if (this.reducedMotionQuery?.matches) {
      this.floatSpeed = Math.min(this.floatSpeed, 0.4);
    }
  }

  private bindEvents(): void {
    window.addEventListener('resize', this.handleResize);
    document.addEventListener('visibilitychange', this.handleVisibilityChange);
    this.reducedMotionQuery?.addEventListener('change', this.handleReducedMotionChange);

    const canvas = this.renderer.domElement;
    canvas.addEventListener('webglcontextlost', this.handleContextLost);
    canvas.addEventListener('webglcontextrestored', this.handleContextRestored);

    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => this.resize());
      this.resizeObserver.observe(this.hostEl);
    }
  }

  private startLoop(): void {
    if (this.rafId !== null || this.disposed || this.paused) return;
    const tick = (now: number) => {
      if (this.disposed || this.paused) {
        this.rafId = null;
        return;
      }
      const dt = this.lastTimestamp === 0 ? 0.016 : Math.min((now - this.lastTimestamp) / 1000, 0.05);
      this.lastTimestamp = now;
      this.elapsedTime += dt;
      this.stepFrame(dt, this.elapsedTime);
      this.rafId = requestAnimationFrame(tick);
    };
    this.rafId = requestAnimationFrame(tick);
  }

  private stopLoop(): void {
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  // ---------------------------------------------------------------------------
  // Public API
  // ---------------------------------------------------------------------------

  getState(): JellyExpressionId {
    return this.state;
  }

  setState(nextId: JellyExpressionId): void {
    if (this.disposed || !isValidExpression(nextId)) return;
    this.state = nextId;
    this.s.squashY.impulse(2.8 * this.jellyBounce);
    this.s.squashX.impulse(-1.7 * this.jellyBounce);

    const impulse = EXPRESSION_STATES[nextId].impulseOnEnter;
    if (impulse?.bodyY) this.s.bodyY.impulse(impulse.bodyY);
    if (impulse?.squashY) this.s.squashY.impulse(impulse.squashY);
    if (impulse?.squashX) this.s.squashX.impulse(impulse.squashX);
  }

  getTheme(): JellyThemeId {
    return this.activeTheme.id;
  }

  /**
   * Switches active theme and recomputes ONLY the current theme's bell texture and tentacle colors.
   * Disposes the previous bell texture immediately to prevent GPU memory leaks.
   */
  setTheme(theme: JellyThemeId | JellyThemePalette): void {
    if (this.disposed) return;
    const next = resolveTheme(theme);
    this.activeTheme = next;

    this.softUniforms.uCool.value.set(next.coolRim);
    this.softUniforms.uWarm.value.set(next.warmRim);
    this.cavityLight.color.set(next.cavityLight);
    this.bell.setTheme(next, this.quality.textureQuality);
    this.face.setTheme(next);
    this.tentacles.applyTheme(next);

    if (this.persistSettings) {
      saveJellySettings({ theme: next.id }, this.storageKey);
    }
  }

  getQuality(): JellyQualityOptions {
    return { ...this.quality };
  }

  setQualityPreset(preset: JellyQualityPreset): void {
    this.setQuality(QUALITY_PRESETS[preset]);
  }

  /**
   * Adjusts graphics features at runtime so the host HMS / Tauri app can tune VRAM/GPU cost
   * per customer desktop (e.g., disable transmission bubbles or shadow map).
   */
  setQuality(partial: Partial<JellyQualityOptions>): void {
    if (this.disposed) return;
    const prev = this.quality;
    const next: JellyQualityOptions = { ...prev, ...partial };
    this.quality = next;

    if (next.bubbleMode !== prev.bubbleMode) {
      this.bubbles.setMode(next.bubbleMode);
    }
    if (next.showBubbles !== prev.showBubbles) {
      this.bubbles.setVisible(next.showBubbles);
    }
    if (next.shadowMap !== prev.shadowMap) {
      this.renderer.shadowMap.enabled = next.shadowMap;
      this.keyLight.castShadow = next.shadowMap;
      this.bell.setShadows(next.shadowMap);
      this.tentacles.setShadows(next.shadowMap);
    }
    if (next.maxPixelRatio !== prev.maxPixelRatio) {
      this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, next.maxPixelRatio));
      this.resize();
    }
    if (next.textureQuality !== prev.textureQuality) {
      this.bell.setTheme(this.activeTheme, next.textureQuality);
    }

    if (this.persistSettings) {
      saveJellySettings({ quality: next }, this.storageKey);
    }
  }

  setClayMode(enabled: boolean): void {
    if (this.disposed) return;
    this.clayMode = enabled;
    this.bell.setClayMode(enabled);
    this.tentacles.setClayMode(enabled, this.bell.clayMaterial);
    if (this.persistSettings) {
      saveJellySettings({ clayMode: enabled }, this.storageKey);
    }
  }

  setPhysics(opts: JellyPhysicsOptions): void {
    if (this.disposed) return;
    if (typeof opts.floatSpeed === 'number') this.floatSpeed = opts.floatSpeed;
    if (typeof opts.jellyBounce === 'number') this.jellyBounce = opts.jellyBounce;
    if (typeof opts.cursorTracking === 'boolean') this.cursorTracking = opts.cursorTracking;
    if (this.persistSettings) {
      saveJellySettings(
        {
          floatSpeed: this.floatSpeed,
          jellyBounce: this.jellyBounce,
          cursorTracking: this.cursorTracking,
        },
        this.storageKey,
      );
    }
  }

  setCameraMode(mode: 'widget' | 'stage'): void {
    if (this.disposed) return;
    this.cameraMode = mode;
    this.camera.position.set(0.15, 0.35, mode === 'widget' ? 5.4 : 4.85);
  }

  setLookTarget(nx: number, ny: number): void {
    this.lookTarget.x = THREE.MathUtils.clamp(nx, -1, 1);
    this.lookTarget.y = THREE.MathUtils.clamp(ny, -1, 1);
  }

  setPaused(paused: boolean): void {
    if (this.disposed || this.paused === paused) return;
    this.paused = paused;
    if (paused) {
      this.stopLoop();
    } else if (!document.hidden) {
      this.lastTimestamp = 0;
      this.startLoop();
    }
  }

  poke(): void {
    if (this.disposed) return;
    this.pokeTimer = 0.75;
    this.s.squashY.impulse(-5.6 * this.jellyBounce);
    this.s.squashX.impulse(4.8 * this.jellyBounce);
    this.s.bodyY.impulse(2.0);
    this.onPokeCb?.();
  }

  twirl(): void {
    if (this.disposed) return;
    this.twirlAngle = Math.PI * 2;
    this.poke();
    this.onTwirlCb?.();
  }

  /**
   * Raycasts against Jelly's 3D body meshes for pixel-accurate click-through hit testing.
   */
  hitTest(clientX: number, clientY: number): boolean {
    if (this.disposed) return false;
    const rect = this.renderer.domElement.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const nx = ((clientX - rect.left) / rect.width) * 2 - 1;
    const ny = -((clientY - rect.top) / rect.height) * 2 + 1;
    if (Math.abs(nx) > 1 || Math.abs(ny) > 1) return false;

    this.tentacles.computeBoundingSpheres();
    this.pointer.set(nx, ny);
    this.raycaster.setFromCamera(this.pointer, this.camera);
    return this.raycaster.intersectObjects(this.hitTargets, false).length > 0;
  }

  getDomElement(): HTMLCanvasElement {
    return this.renderer.domElement;
  }

  resize(): void {
    if (this.disposed || !this.hostEl) return;
    const w = this.hostEl.clientWidth || 240;
    const h = this.hostEl.clientHeight || 240;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.stopLoop();

    window.removeEventListener('resize', this.handleResize);
    document.removeEventListener('visibilitychange', this.handleVisibilityChange);
    this.reducedMotionQuery?.removeEventListener('change', this.handleReducedMotionChange);
    this.resizeObserver?.disconnect();
    this.resizeObserver = null;

    const canvas = this.renderer.domElement;
    canvas.removeEventListener('webglcontextlost', this.handleContextLost);
    canvas.removeEventListener('webglcontextrestored', this.handleContextRestored);

    this.bell.dispose();
    this.face.dispose();
    this.tentacles.dispose();
    this.bubbles.dispose();
    this.props.dispose();

    this.contactShadowGeo.dispose();
    this.contactShadowMat.dispose();
    this.contactShadowTex.dispose();

    this.renderer.dispose();
    if (canvas.parentElement) {
      canvas.parentElement.removeChild(canvas);
    }
  }

  // ---------------------------------------------------------------------------
  // Data-driven Frame Step
  // ---------------------------------------------------------------------------

  private stepFrame(dt: number, t: number): void {
    const spec = EXPRESSION_STATES[this.state];

    // Automatic blink
    let blink = false;
    if (spec.allowBlink !== false) {
      this.blinkTimer -= dt;
      if (this.blinkTimer <= 0) this.blinkTimer = 2.8 + Math.random() * 2.7;
      blink = this.blinkTimer < 0.12;
    }

    if (this.pokeTimer > 0) this.pokeTimer = Math.max(0, this.pokeTimer - dt);
    const poked = this.pokeTimer > 0;

    if (this.twirlAngle > 0.001) {
      const step = Math.min(this.twirlAngle, dt * 11);
      this.twirlAngle -= step;
      this.jellyBody.rotation.y += step;
    } else {
      this.jellyBody.rotation.y = THREE.MathUtils.lerp(this.jellyBody.rotation.y, 0, 0.12);
    }

    // Body pose from state data
    const waveY = Math.sin(t * 2.1 * this.floatSpeed) * 0.09 * (spec.floatWaveFactor ?? 1);
    const bounceY = spec.bounceAmp ? Math.abs(Math.sin(t * (spec.bounceFreq ?? 5))) * spec.bounceAmp : 0;
    const bodyY = (spec.bodyY ?? 0.16) + waveY + bounceY;

    let rotX = spec.tiltX ?? 0;
    let rotY = 0;
    let rotZ =
      spec.tiltZ !== undefined
        ? spec.tiltZ
        : spec.swayAmp
          ? Math.sin(t * (spec.swayFreq ?? 2)) * spec.swayAmp
          : spec.shiverAmp
            ? Math.sin(t * 28) * spec.shiverAmp
            : Math.sin(t * 1.1 * this.floatSpeed) * 0.04;

    const sqWaveAmp = spec.squashWaveAmp ?? 0.03 * this.jellyBounce;
    const sqWaveFreq = spec.squashWaveFreq ?? 2.1 * this.floatSpeed;
    const sqWavePhase = spec.squashWaveFreq !== undefined ? 0 : -0.6;
    const sqWave = Math.sin(t * sqWaveFreq + sqWavePhase) * sqWaveAmp;
    const sqX = (spec.squashBias?.[0] ?? 1) + sqWave;
    const sqY = (spec.squashBias?.[1] ?? 1) - sqWave;

    const lMode: EyeMode = poked ? 'happy' : spec.leftEye;
    const rMode: EyeMode = poked ? 'happy' : spec.rightEye;
    const activeMouth: MouthId = poked ? 'smileD' : spec.mouth;

    const track = this.cursorTracking && spec.trackCursor !== false;
    const gx = track ? this.lookTarget.x : (spec.gazeOverride?.[0] ?? 0);
    const gy = track ? this.lookTarget.y : (spec.gazeOverride?.[1] ?? 0);
    if (track) {
      rotY += gx * 0.28;
      rotX += -gy * 0.16;
    }

    // Step springs
    this.s.bodyY.set(bodyY);
    this.s.bodyRotX.set(rotX);
    this.s.bodyRotY.set(rotY);
    this.s.bodyRotZ.set(rotZ);
    this.s.squashX.set(sqX);
    this.s.squashY.set(sqY);
    this.s.gazeX.set(gx * 0.028);
    this.s.gazeY.set(gy * 0.025);

    this.s.lOpen.set(blink || lMode !== 'open' ? 0.001 : 1);
    this.s.rOpen.set(blink || rMode !== 'open' ? 0.001 : 1);
    this.s.lChev.set(lMode === 'chevron' ? 1 : 0.001);
    this.s.rChev.set(rMode === 'chevron' ? 1 : 0.001);
    this.s.lHappy.set(lMode === 'happy' ? 1 : 0.001);
    this.s.rHappy.set(rMode === 'happy' ? 1 : 0.001);
    this.s.lSleep.set(lMode === 'sleep' ? 1 : 0.001);
    this.s.rSleep.set(rMode === 'sleep' ? 1 : 0.001);

    this.s.lidScale.set(spec.lid ? 1 : 0.001);
    this.s.browScale.set(spec.brows ? 1 : 0.001);
    this.s.lBrowRot.set(spec.brows?.[0] ?? 0);
    this.s.rBrowRot.set(spec.brows?.[1] ?? 0);

    this.jellyBody.position.y = this.s.bodyY.step(dt);
    this.jellyBody.rotation.x = this.s.bodyRotX.step(dt);
    if (this.twirlAngle <= 0.001) {
      this.jellyBody.rotation.y = this.s.bodyRotY.step(dt);
    }
    this.jellyBody.rotation.z = this.s.bodyRotZ.step(dt);

    const sx = this.s.squashX.step(dt);
    const sy = this.s.squashY.step(dt);
    this.jellyBody.scale.set(sx, sy, sx);

    const shScale = THREE.MathUtils.clamp(1.15 - this.jellyBody.position.y * 0.28, 0.75, 1.35);
    this.contactShadow.scale.setScalar(shScale);

    // Eyes & mouth
    const cgx = this.s.gazeX.step(dt);
    const cgy = this.s.gazeY.step(dt);
    this.applyEyeSprings(this.face.leftEye, cgx, cgy, this.s.lOpen, this.s.lChev, this.s.lHappy, this.s.lSleep, dt);
    this.applyEyeSprings(this.face.rightEye, cgx, cgy, this.s.rOpen, this.s.rChev, this.s.rHappy, this.s.rSleep, dt);

    const ls = Math.max(0.001, this.s.lidScale.step(dt));
    this.face.leftEye.lid.scale.setScalar(ls);
    this.face.rightEye.lid.scale.setScalar(ls);

    const bs = Math.max(0.001, this.s.browScale.step(dt));
    this.face.leftEye.brow.scale.setScalar(bs);
    this.face.rightEye.brow.scale.setScalar(bs);
    this.face.leftEye.brow.rotation.z = Math.PI / 2 + this.s.lBrowRot.step(dt);
    this.face.rightEye.brow.rotation.z = Math.PI / 2 + this.s.rBrowRot.step(dt);

    (Object.keys(this.face.mouths) as MouthId[]).forEach((k) => {
      this.mouthSprings[k].set(k === activeMouth ? 1 : 0.001);
      this.face.mouths[k].scale.setScalar(Math.max(0.001, this.mouthSprings[k].step(dt)));
    });

    // Tentacles, bubbles, props
    this.tentacles.update(
      spec.tentaclePose ?? 'rest',
      dt,
      t,
      this.floatSpeed,
      spec.tentacleWaveAmp ?? 1,
    );
    this.bubbles.update(t, poked);

    this.activePropsSet.clear();
    for (const p of spec.props) this.activePropsSet.add(p);
    this.props.update(this.activePropsSet, t, poked);

    this.renderer.render(this.scene, this.camera);
  }

  private applyEyeSprings(
    eye: EyeRig,
    cgx: number,
    cgy: number,
    openSpring: SpringValue,
    chevSpring: SpringValue,
    happySpring: SpringValue,
    sleepSpring: SpringValue,
    dt: number,
  ): void {
    eye.catchGroup.position.set(cgx, cgy, 0.058);
    eye.openGroup.scale.set(1, Math.max(0.001, openSpring.step(dt)), 1);
    eye.chevron.scale.setScalar(Math.max(0.001, chevSpring.step(dt)));
    eye.happyArc.scale.setScalar(Math.max(0.001, happySpring.step(dt)));
    eye.sleepArc.scale.setScalar(Math.max(0.001, sleepSpring.step(dt)));
  }
}
