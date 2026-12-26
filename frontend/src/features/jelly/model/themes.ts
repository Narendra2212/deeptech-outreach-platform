/**
 * Theme palettes & saved settings persistence for Jelly.
 * Only the currently selected theme's texture/colors are computed at runtime.
 */

export type BuiltinThemeId = 'lavender' | 'aqua' | 'pearl' | 'mint' | 'blush';
export type JellyThemeId = BuiltinThemeId;

export interface JellyThemePalette {
  id: JellyThemeId;
  label: string;
  swatch: string;
  /** [0: apex, 1: upper, 2: mid, 3: rim, 4: cavity, 5: tentacle tip] */
  stops: readonly [string, string, string, string, string, string];
  /** Cool left rim light hex */
  coolRim: string;
  /** Warm right rim light hex */
  warmRim: string;
  /** Under-bell point light hex */
  cavityLight: number;
  /** Soft sheen tint */
  sheenColor: number;
  /** Blush RGB triplet (e.g. "255,120,180") */
  blushRgb: string;
  /** Top highlight RGB triplet */
  highlightRgb: string;
  /** Stage CSS gradient background for standalone/demo usage */
  backdropGradient: string;
}

export const JELLY_THEMES: Record<JellyThemeId, JellyThemePalette> = {
  lavender: {
    id: 'lavender',
    label: 'Lavender',
    swatch: '#b294ff',
    stops: ['#FCF1FF', '#EDDBFF', '#CFB8FF', '#B294FF', '#6C49FF', '#FFE3E4'],
    coolRim: '#8B7CFF',
    warmRim: '#FFC4DE',
    cavityLight: 0xa288ff,
    sheenColor: 0xffe6f4,
    blushRgb: '255,120,180',
    highlightRgb: '255,236,240',
    backdropGradient: 'radial-gradient(circle at 50% 42%, #ffffff 0%, #f4eeff 46%, #e7dcff 100%)',
  },
  aqua: {
    id: 'aqua',
    label: 'Aqua',
    swatch: '#63d6d2',
    stops: ['#F4FFFF', '#D9FAF6', '#ABEBE6', '#7FD9D7', '#35B5B8', '#F4FFF6'],
    coolRim: '#4FC3D9',
    warmRim: '#D6FFE9',
    cavityLight: 0x67e8f9,
    sheenColor: 0xe6ffff,
    blushRgb: '255,134,174',
    highlightRgb: '240,255,254',
    backdropGradient: 'radial-gradient(circle at 50% 42%, #ffffff 0%, #eafaf8 48%, #d4f1ee 100%)',
  },
  pearl: {
    id: 'pearl',
    label: 'Pearl',
    swatch: '#efb4a8',
    stops: ['#FFFDF8', '#FFEDE2', '#FAD3C4', '#EFB4A8', '#D97F78', '#FFF2DE'],
    coolRim: '#E59AA6',
    warmRim: '#FFDDB8',
    cavityLight: 0xfdba74,
    sheenColor: 0xfff0e6,
    blushRgb: '255,126,154',
    highlightRgb: '255,248,240',
    backdropGradient: 'radial-gradient(circle at 50% 42%, #ffffff 0%, #fff7f0 48%, #f8e8dc 100%)',
  },
  mint: {
    id: 'mint',
    label: 'Mint',
    swatch: '#7fd9b8',
    stops: ['#F6FFF9', '#DCFCEB', '#B5F0D4', '#7FD9B8', '#38A889', '#FFF8E6'],
    coolRim: '#5BC8A7',
    warmRim: '#E5FFD8',
    cavityLight: 0x6ee7b7,
    sheenColor: 0xebfff5,
    blushRgb: '255,136,172',
    highlightRgb: '244,255,248',
    backdropGradient: 'radial-gradient(circle at 50% 42%, #ffffff 0%, #ecfdf5 48%, #d1fae5 100%)',
  },
  blush: {
    id: 'blush',
    label: 'Blush',
    swatch: '#f6a6c7',
    stops: ['#FFF7FB', '#FFE2F0', '#FBC4DE', '#F6A6C7', '#D95E97', '#FFF0DB'],
    coolRim: '#E07CB4',
    warmRim: '#FFE0CF',
    cavityLight: 0xf9a8d4,
    sheenColor: 0xffeef7,
    blushRgb: '255,105,160',
    highlightRgb: '255,242,248',
    backdropGradient: 'radial-gradient(circle at 50% 42%, #ffffff 0%, #fdf2f8 48%, #fce7f3 100%)',
  },
};

export const JELLY_THEME_LIST: JellyThemePalette[] = Object.values(JELLY_THEMES);

export function resolveTheme(theme: JellyThemeId | JellyThemePalette): JellyThemePalette {
  if (typeof theme === 'string') {
    return JELLY_THEMES[theme] ?? JELLY_THEMES.lavender;
  }
  return theme;
}

export type BubbleRenderMode = 'transmission' | 'simple';
export type TextureQualityMode = 'compact' | 'hd';

export interface JellyQualityOptions {
  /** 'transmission' = physical refraction; 'simple' = cheap transparency (~14 MB saved + 1 render pass). */
  bubbleMode: BubbleRenderMode;
  /** Toggle directional shadow map (~8 MB saved when false; soft floor contact shadow stays). */
  shadowMap: boolean;
  /** Cap devicePixelRatio (default 1.5 for desktop widget efficiency). */
  maxPixelRatio: number;
  /** Bell texture size ('compact' = 512x256, 'hd' = 1024x512). */
  textureQuality: TextureQualityMode;
  /** Toggle floating ambient bubbles visibility. */
  showBubbles: boolean;
}

export type JellyQualityPreset = 'high' | 'balanced' | 'low';

export const QUALITY_PRESETS: Record<JellyQualityPreset, JellyQualityOptions> = {
  high: {
    bubbleMode: 'transmission',
    shadowMap: true,
    maxPixelRatio: 2,
    textureQuality: 'hd',
    showBubbles: true,
  },
  balanced: {
    bubbleMode: 'simple',
    shadowMap: false,
    maxPixelRatio: 1.5,
    textureQuality: 'compact',
    showBubbles: true,
  },
  low: {
    bubbleMode: 'simple',
    shadowMap: false,
    maxPixelRatio: 1.25,
    textureQuality: 'compact',
    showBubbles: false,
  },
};

export interface JellySavedSettings {
  theme: JellyThemeId;
  clayMode: boolean;
  floatSpeed: number;
  jellyBounce: number;
  cursorTracking: boolean;
  quality: JellyQualityOptions;
  dockOffset?: { x: number; y: number };
}

export const DEFAULT_JELLY_SETTINGS: JellySavedSettings = {
  theme: 'lavender',
  clayMode: false,
  floatSpeed: 1.0,
  jellyBounce: 1.0,
  cursorTracking: true,
  quality: { ...QUALITY_PRESETS.high },
};

const DEFAULT_STORAGE_KEY = 'jelly.companion.settings.v1';

/**
 * Safely reads saved Jelly settings (works in Browser & Tauri WebView).
 */
export function loadJellySettings(storageKey = DEFAULT_STORAGE_KEY): JellySavedSettings {
  try {
    if (typeof window === 'undefined' || !window.localStorage) {
      return { ...DEFAULT_JELLY_SETTINGS, quality: { ...DEFAULT_JELLY_SETTINGS.quality } };
    }
    const raw = window.localStorage.getItem(storageKey);
    if (!raw) {
      return { ...DEFAULT_JELLY_SETTINGS, quality: { ...DEFAULT_JELLY_SETTINGS.quality } };
    }
    const parsed = JSON.parse(raw) as Partial<JellySavedSettings>;
    const theme: JellyThemeId =
      parsed.theme && parsed.theme in JELLY_THEMES ? parsed.theme : DEFAULT_JELLY_SETTINGS.theme;

    return {
      theme,
      clayMode: Boolean(parsed.clayMode),
      floatSpeed: typeof parsed.floatSpeed === 'number' ? parsed.floatSpeed : 1.0,
      jellyBounce: typeof parsed.jellyBounce === 'number' ? parsed.jellyBounce : 1.0,
      cursorTracking: typeof parsed.cursorTracking === 'boolean' ? parsed.cursorTracking : true,
      quality: {
        bubbleMode: parsed.quality?.bubbleMode === 'simple' ? 'simple' : 'transmission',
        shadowMap: typeof parsed.quality?.shadowMap === 'boolean' ? parsed.quality.shadowMap : true,
        maxPixelRatio:
          typeof parsed.quality?.maxPixelRatio === 'number' ? parsed.quality.maxPixelRatio : 2,
        textureQuality: parsed.quality?.textureQuality === 'compact' ? 'compact' : 'hd',
        showBubbles:
          typeof parsed.quality?.showBubbles === 'boolean' ? parsed.quality.showBubbles : true,
      },
      dockOffset:
        parsed.dockOffset &&
        typeof parsed.dockOffset.x === 'number' &&
        typeof parsed.dockOffset.y === 'number'
          ? { x: parsed.dockOffset.x, y: parsed.dockOffset.y }
          : undefined,
    };
  } catch {
    return { ...DEFAULT_JELLY_SETTINGS, quality: { ...DEFAULT_JELLY_SETTINGS.quality } };
  }
}

export function saveJellySettings(
  settings: Partial<JellySavedSettings>,
  storageKey = DEFAULT_STORAGE_KEY,
): void {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return;
    const current = loadJellySettings(storageKey);
    const merged: JellySavedSettings = {
      ...current,
      ...settings,
      quality: {
        ...current.quality,
        ...(settings.quality ?? {}),
      },
    };
    window.localStorage.setItem(storageKey, JSON.stringify(merged));
  } catch {
    // Ignore storage failures in restricted WebViews / private mode
  }
}
