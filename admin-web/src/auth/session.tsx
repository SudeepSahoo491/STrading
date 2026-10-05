/**
 * The signed-in staff session (D-083 item 3): who is signed in, their capabilities, the CSRF
 * token and the session limits. The session itself is the HttpOnly cookie set by admin-api; this
 * context only mirrors what `/v1/admin/auth/session` returns, and every decision stays on the
 * server. Capabilities here only decide what the panel shows.
 */

import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

import { ApiError, get, onSessionExpired, post, setCsrfToken } from "../api/client";
import type { StaffSession } from "../api/types";

interface SessionValue {
  session: StaffSession | null;
  loading: boolean;
  refresh: () => Promise<void>;
  adopt: (session: StaffSession) => void;
  logout: () => Promise<void>;
  can: (capability: string) => boolean;
}

const SessionContext = createContext<SessionValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<StaffSession | null>(null);
  const [loading, setLoading] = useState(true);

  const adopt = useCallback((next: StaffSession) => {
    setCsrfToken(next.csrf_token);
    setSession(next);
  }, []);

  const clear = useCallback(() => {
    setCsrfToken(null);
    setSession(null);
  }, []);

  const refresh = useCallback(
    () =>
      get<StaffSession>("/v1/admin/auth/session")
        .then(adopt)
        .catch((error: unknown) => {
          if (error instanceof ApiError && error.status === 401) clear();
          else throw error;
        })
        .finally(() => setLoading(false)),
    [adopt, clear],
  );

  const logout = useCallback(async () => {
    try {
      await post("/v1/admin/auth/logout");
    } finally {
      clear();
    }
  }, [clear]);

  useEffect(() => {
    onSessionExpired(clear);
    get<StaffSession>("/v1/admin/auth/session")
      .then(adopt)
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 401) clear();
      })
      .finally(() => setLoading(false));
    return () => onSessionExpired(null);
  }, [adopt, clear]);

  const value = useMemo<SessionValue>(
    () => ({
      session,
      loading,
      refresh,
      adopt,
      logout,
      can: (capability: string) => session?.capabilities.includes(capability) ?? false,
    }),
    [session, loading, refresh, adopt, logout],
  );
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error("useSession outside SessionProvider");
  return value;
}
