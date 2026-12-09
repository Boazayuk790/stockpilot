import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, login, logout, onSessionEnded, register, type Me } from "./api";
import { AuthContext } from "./auth-context";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);

  useEffect(() => {
    onSessionEnded(() => setMe(null));
  }, []);

  const signIn = useCallback(async (email: string, password: string, tenantId?: string) => {
    await login(email, password, tenantId);
    setMe(await api<Me>("/auth/me"));
  }, []);

  const signUp = useCallback(
    async (email: string, password: string, tenantName: string) => {
      await register(email, password, tenantName);
      await signIn(email, password);
    },
    [signIn],
  );

  const signOut = useCallback(async () => {
    await logout();
    setMe(null);
  }, []);

  const value = useMemo(() => ({ me, signIn, signUp, signOut }), [me, signIn, signUp, signOut]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}