import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from 'react';
import { AuthUser } from '../types';
import { fantasyApi } from '../services/fantasyApi';
import { setTokenGetter, setUnauthorizedHandler, setSessionRefresher } from '../services/http';

const STORAGE_KEY = 'fantasyFusion.auth';

interface StoredAuth {
  accessToken: string;
  refreshToken: string;
  user: AuthUser;
}

interface AuthContextValue {
  user: AuthUser | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  login: (email: string, password: string) => Promise<AuthUser>;
  signup: (email: string, password: string, acceptTerms: boolean) => Promise<AuthUser>;
  // Replace the stored user (e.g. with the one returned by link/verify)
  setUser: (user: AuthUser) => void;
  // Re-fetch the user from /auth/me
  refreshUser: () => Promise<AuthUser | null>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

function readStoredAuth(): StoredAuth | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as StoredAuth) : null;
  } catch {
    return null;
  }
}

function writeStoredAuth(auth: StoredAuth | null) {
  try {
    if (auth) {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(auth));
    } else {
      localStorage.removeItem(STORAGE_KEY);
    }
  } catch {
    // localStorage unavailable (private mode, etc.) — session just won't persist
  }
}

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [auth, setAuth] = useState<StoredAuth | null>(() => readStoredAuth());
  const [isLoading] = useState(false);
  const authRef = useRef(auth);
  authRef.current = auth;

  const logout = useCallback(() => {
    authRef.current = null;
    setAuth(null);
    writeStoredAuth(null);
  }, []);

  const storeSession = useCallback((next: StoredAuth) => {
    // Update the ref immediately too: a request retried right after a token
    // refresh must not read the old token while React re-renders.
    authRef.current = next;
    setAuth(next);
    writeStoredAuth(next);
    return next.user;
  }, []);

  useEffect(() => {
    setTokenGetter(() => authRef.current?.accessToken ?? null);
    setUnauthorizedHandler(() => logout());
    setSessionRefresher(async () => {
      const current = authRef.current;
      if (!current?.refreshToken) return null;
      const next = await fantasyApi.refreshSession(current.refreshToken);
      storeSession(next);
      return next.accessToken;
    });
    return () => {
      setTokenGetter(null);
      setUnauthorizedHandler(null);
      setSessionRefresher(null);
    };
  }, [logout, storeSession]);

  const login = useCallback(async (email: string, password: string) => {
    return storeSession(await fantasyApi.login(email, password));
  }, [storeSession]);

  const signup = useCallback(async (email: string, password: string, acceptTerms: boolean) => {
    return storeSession(await fantasyApi.signup(email, password, acceptTerms));
  }, [storeSession]);

  const setUser = useCallback((user: AuthUser) => {
    const current = authRef.current;
    if (current) {
      storeSession({ ...current, user });
    }
  }, [storeSession]);

  const refreshUser = useCallback(async () => {
    if (!authRef.current) return null;
    const user = await fantasyApi.getMe();
    setUser(user);
    return user;
  }, [setUser]);

  // The stored user can be stale (verified an email in another tab, suspended
  // by an admin, ...): re-read it from the server once per page load.
  useEffect(() => {
    if (authRef.current) {
      refreshUser().catch(() => {});
    }
  }, [refreshUser]);

  const value: AuthContextValue = {
    user: auth?.user ?? null,
    isAuthenticated: !!auth,
    isLoading,
    login,
    signup,
    setUser,
    refreshUser,
    logout,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return ctx;
}
