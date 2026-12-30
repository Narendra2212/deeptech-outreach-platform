import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react';
import { api, clearSession, setSignedInAs } from './api';

export interface AuthUser {
  id?: number;
  name: string;
  full_name?: string;
  email?: string;
  role?: string;
  verified?: boolean;
  permissions: string[];
  must_add_second_step?: boolean;
  two_factor_enabled?: boolean;
}

export interface ReadinessFeature {
  key: string;
  label?: string;
  ready: boolean;
  missing?: string[];
  note?: string;
}

export interface ActiveLlmInfo {
  provider: string;
  model: string;
  free_tier_supported?: boolean;
  has_external_llm?: boolean;
}

export interface ReadinessStatus {
  features: ReadinessFeature[];
  active_llm?: ActiveLlmInfo;
  backup?: { status?: string; age_hours?: number; message?: string };
}

interface AuthContextValue {
  user: AuthUser | null;
  readiness: ReadinessStatus | null;
  loading: boolean;
  refresh: () => Promise<void>;
  signOut: () => Promise<void>;
  hasAnyPerm: (perms?: string[]) => boolean;
  featureReady: (key: string) => boolean;
  featureNote: (key: string) => string;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [readiness, setReadiness] = useState<ReadinessStatus | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const me = await api.get<AuthUser>('/api/auth/me');
      setUser(me);
      setSignedInAs(me.verified ? me.name : null);
      try {
        const status = await api.get<ReadinessStatus>('/api/settings/readiness');
        setReadiness(status);
      } catch {
        setReadiness(null);
      }
    } catch {
      setUser(null);
      setReadiness(null);
      setSignedInAs(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const signOut = useCallback(async () => {
    try {
      await api.post('/api/auth/logout');
    } catch {
      // Ignore if already expired or using API key
    }
    clearSession();
    setUser(null);
    setReadiness(null);
  }, []);

  const hasAnyPerm = useCallback(
    (perms?: string[]) => {
      if (!perms || perms.length === 0) return true;
      if (!user) return false;
      return perms.some((p) => user.permissions?.includes(p));
    },
    [user],
  );

  const featureReady = useCallback(
    (key: string) => {
      const f = (readiness?.features ?? []).find((x) => x.key === key);
      return f ? f.ready : false;
    },
    [readiness],
  );

  const featureNote = useCallback(
    (key: string) => {
      const f = (readiness?.features ?? []).find((x) => x.key === key);
      if (!f || f.ready) return '';
      const missing = (f.missing ?? []).join(', ');
      return missing ? `${f.note ?? ''} Missing: ${missing}.` : (f.note ?? '');
    },
    [readiness],
  );

  return (
    <AuthContext.Provider
      value={{ user, readiness, loading, refresh, signOut, hasAnyPerm, featureReady, featureNote }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}
