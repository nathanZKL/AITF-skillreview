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

  useEffect(() => {
    let active = true;
    apiGet<Me>("/auth/me")
      .then((me) => active && setUser(me))
      .catch((e: unknown) => {
        if (!(e instanceof ApiError && e.status === 401)) throw e;
      })
      .finally(() => active && setLoading(false));
    return () => {
      active = false;
    };
  }, []);

  const signIn = async (username: string, password: string) => {
    setUser(await apiPost<Me>("/auth/login", { username, password }));
  };
  const signOut = async () => {
    await apiPost("/auth/logout");
    setUser(null);
  };

  return <AuthContext value={{ user, loading, signIn, signOut }}>{children}</AuthContext>;
}

export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("useAuth must be used inside AuthProvider");
  return auth;
}
