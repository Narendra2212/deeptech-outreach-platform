import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';

export type ThemeMode = 'light' | 'dark';
export type JellyPaletteId = 'lavender' | 'aqua' | 'pearl' | 'mint' | 'blush';

export const JELLY_PALETTES: { id: JellyPaletteId; label: string; swatch: string }[] = [
  { id: 'lavender', label: 'Lavender', swatch: '#b294ff' },
  { id: 'aqua', label: 'Aqua', swatch: '#63d6d2' },
  { id: 'pearl', label: 'Pearl', swatch: '#efb4a8' },
  { id: 'mint', label: 'Mint', swatch: '#7fd9b8' },
  { id: 'blush', label: 'Blush', swatch: '#f6a6c7' },
];

interface ThemeContextValue {
  theme: ThemeMode;
  palette: JellyPaletteId;
  toggle: () => void;
  setTheme: (theme: ThemeMode) => void;
  setPalette: (palette: JellyPaletteId) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);
const MODE_KEY = 'aerora.theme';
const PALETTE_KEY = 'aerora.jellyPalette';

function getInitialMode(): ThemeMode {
  const stored = localStorage.getItem(MODE_KEY);
  if (stored === 'dark' || stored === 'light') return stored;
  return 'light';
}

function getInitialPalette(): JellyPaletteId {
  const stored = localStorage.getItem(PALETTE_KEY) as JellyPaletteId | null;
  if (stored && JELLY_PALETTES.some((p) => p.id === stored)) return stored;
  return 'lavender';
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<ThemeMode>(getInitialMode);
  const [palette, setPaletteState] = useState<JellyPaletteId>(getInitialPalette);

  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle('dark', theme === 'dark');
    root.setAttribute('data-palette', palette);
    localStorage.setItem(MODE_KEY, theme);
    localStorage.setItem(PALETTE_KEY, palette);
  }, [theme, palette]);

  return (
    <ThemeContext.Provider
      value={{
        theme,
        palette,
        toggle: () => setThemeState((t) => (t === 'dark' ? 'light' : 'dark')),
        setTheme: setThemeState,
        setPalette: setPaletteState,
      }}
    >
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error('useTheme must be used inside ThemeProvider');
  return ctx;
}
