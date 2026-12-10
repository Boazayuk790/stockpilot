const BASE: string = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

export type Role = "owner" | "manager" | "staff" | "viewer";
export interface Tokens {
  access_token: string;
  refresh_token: string;
  expires_in: number;
  tenant_id: string;
}
export interface Me {
  user_id: string;
  tenant_id: string;
  role: Role;
}
export interface Member {
  user_id: string;
  email: string;
  role: Role;
  is_active: boolean;
}
export interface TenantChoice {
  tenant_id: string;
  name: string;
  role: Role;
}

export class ApiError extends Error {
  status: number;
  body: unknown;
  constructor(status: number, body: unknown) {
    super(`HTTP ${status}`);
    this.status = status;
    this.body = body;
  }
}

// Tokens live in module memory only. Never localStorage or sessionStorage.
let tokens: Tokens | null = null;
let sessionEnded: () => void = () => {};
export function onSessionEnded(fn: () => void): void {
  sessionEnded = fn;
}

// Single-flight: concurrent 401s share one refresh. A second refresh with the same
// token would look like theft to the server and revoke the whole session.
let inflightRefresh: Promise<boolean> | null = null;

function refreshOnce(): Promise<boolean> {
  const current = tokens;
  if (!current) return Promise.resolve(false);
  inflightRefresh ??= (async () => {
    try {
      const res = await fetch(`${BASE}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: current.refresh_token }),
      });
      if (!res.ok) {
        tokens = null;
        return false;
      }
      tokens = (await res.json()) as Tokens;
      return true;
    } catch {
      return false; // network error: keep the session, let the caller see a failure
    } finally {
      inflightRefresh = null;
    }
  })();
  return inflightRefresh;
}

interface Options {
  method?: string;
  body?: unknown;
  auth?: boolean;
  headers?: Record<string, string>;
}

export async function api<T>(
  path: string,
  { method = "GET", body, auth = true, headers = {} }: Options = {},
): Promise<T> {
  const send = () =>
    fetch(`${BASE}${path}`, {
      method,
      headers: {
        "Content-Type": "application/json",
        ...headers,
        ...(auth && tokens ? { Authorization: `Bearer ${tokens.access_token}` } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });

  let res = await send();
  if (res.status === 401 && auth) {
    if (await refreshOnce()) res = await send();
    else if (tokens === null) sessionEnded();
  }
  const text = await res.text();
  const data: unknown = text ? JSON.parse(text) : null;
  if (!res.ok) throw new ApiError(res.status, data);
  return data as T;
}

export async function login(email: string, password: string, tenantId?: string): Promise<void> {
  tokens = await api<Tokens>("/auth/login", {
    method: "POST",
    body: { email, password, tenant_id: tenantId },
    auth: false,
  });
}

export async function register(
  email: string,
  password: string,
  tenantName: string,
): Promise<void> {
  await api("/auth/register", {
    method: "POST",
    body: { email, password, tenant_name: tenantName },
    auth: false,
  });
}

export async function logout(): Promise<void> {
  const current = tokens;
  tokens = null;
  if (current) {
    await api("/auth/logout", {
      method: "POST",
      body: { refresh_token: current.refresh_token },
      auth: false,
    }).catch(() => undefined);
  }
}

export function tenantChoices(err: unknown): TenantChoice[] | null {
  if (err instanceof ApiError && err.status === 409) {
    const detail = (err.body as { detail?: { code?: string; tenants?: TenantChoice[] } } | null)
      ?.detail;
    if (detail?.code === "tenant_selection_required" && detail.tenants) return detail.tenants;
  }
  return null;
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 401) return "Invalid email or password.";
    if (err.status === 409) return "That email is already registered.";
    if (err.status === 422) return "Check your input. Passwords need 12 to 128 characters.";
    if (err.status === 429) return "Too many attempts. Wait a minute and try again.";
  }
  return "Something went wrong. Please try again.";
}