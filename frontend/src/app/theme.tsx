import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
export type ThemePreference = 'light' | 'dark' | 'system';
const ThemeContext = createContext<{ preference: ThemePreference; active: 'light' | 'dark'; setPreference: (value: ThemePreference) => void } | null>(null);
function storedPreference(): ThemePreference {
  try {
    const value = localStorage.getItem('stocktracker.theme');
    if (value === 'light' || value === 'dark' || value === 'system') return value;
  } catch { /* A blocked preference store must not prevent use. */ }
  return 'system';
}
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [preference, setValue] = useState<ThemePreference>(storedPreference);
  const [systemDark, setSystemDark] = useState(() => matchMedia('(prefers-color-scheme: dark)').matches);
  const active = preference === 'system' ? systemDark ? 'dark' : 'light' : preference;
  useEffect(() => {
    const media = matchMedia('(prefers-color-scheme: dark)');
    const changed = () => setSystemDark(media.matches);
    media.addEventListener('change', changed);
    return () => media.removeEventListener('change', changed);
  }, []);
  useEffect(() => { document.documentElement.dataset.theme = active; }, [active]);
  const setPreference = (value: ThemePreference) => {
    setValue(value);
    try { localStorage.setItem('stocktracker.theme', value); } catch { /* theme still works in memory */ }
  };
  return <ThemeContext value={{ preference, active, setPreference }}>{children}</ThemeContext>;
}
export function useTheme() {
  const value = useContext(ThemeContext);
  if (!value) throw new Error('ThemeProvider is required.');
  return value;
}
