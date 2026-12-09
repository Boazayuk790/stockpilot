import { createContext, useContext } from "react";

import type { Me } from "./api";

export interface AuthState {
  me: Me | null;
  signIn: (email: string, password: string, tenantId?: string) => Promise<void>;
  signUp: (email: string, password: string, tenantName: string) => Promise<void>;
  signOut: () => Promise<void>;
}

export const AuthContext = createContext<AuthState | null>(null);

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}