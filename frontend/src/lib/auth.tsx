import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { api, type User, SESSION_EXPIRED } from './api';

interface AuthState {
  user: User | null;
  loading: boolean;
  login(email: string, password: string): Promise<void>;
  register(name: string, email: string, password: string): Promise<void>;
  logout(): Promise<void>;
}

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    api<{ user: User }>('/auth/me').then((r) => setUser(r.user), () => setUser(null)).finally(() => setLoading(false));
    const expired = () => setUser(null);
    window.addEventListener(SESSION_EXPIRED, expired);
    return () => window.removeEventListener(SESSION_EXPIRED, expired);
  }, []);
  const value: AuthState = {
    user,
    loading,
    async login(email, password) {
      setUser((await api<{ user: User }>('/auth/login', { body: { email, password } })).user);
    },
    async register(name, email, password) {
      setUser((await api<{ user: User }>('/auth/register', { body: { name, email, password } })).user);
    },
    async logout() {
      await api('/auth/logout', { method: 'POST' });
      setUser(null);
    },
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error('useAuth outside AuthProvider');
  return ctx;
}
