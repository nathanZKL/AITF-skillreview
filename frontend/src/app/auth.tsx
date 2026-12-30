import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { ApiError, apiGet, apiPost, type Me } from "../api/client";

type Auth = {
  user: Me | null;
  loading: boolean;
  signIn: (username: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
};

const AuthContext = createContext<Auth | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    apiGet<Me>("/auth/me")
      .then((me) => active && setUser(me))
      .catch((e: unknown) => {
        // Only 401 means signed out; anything else is a service failure, not a sign-in prompt.
        if (active && !(e instanceof ApiError && e.status === 401)) setFailed(true);
      })
      .finally(() => active && setLoading(false));
    return () => {
      active = false;
    };
  }, [attempt]);

  const retry = () => {
    setFailed(false);
    setLoading(true);
    setAttempt((n) => n + 1);
  };

  const signIn = async (username: string, password: string) => {
    setUser(await apiPost<Me>("/auth/login", { username, password }));
  };
  const signOut = async () => {
    await apiPost("/auth/logout");
    setUser(null);
  };

  if (failed) {
    return (
      <main className="auth-page">
        <div className="auth-panel">
          <p role="alert">The service is unavailable right now.</p>
          <button type="button" onClick={retry}>Try again</button>
        </div>
      </main>
    );
  }

  return <AuthContext value={{ user, loading, signIn, signOut }}>{children}</AuthContext>;
}

export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("useAuth must be used inside AuthProvider");
  return auth;
}
