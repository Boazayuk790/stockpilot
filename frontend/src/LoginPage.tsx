import { useState, type FormEvent } from "react";

import { errorMessage, tenantChoices, type TenantChoice } from "./api";
import { useAuth } from "./auth-context";

const input = "w-full rounded border border-slate-300 px-3 py-2";
const button = "rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50";

export default function LoginPage() {
  const { signIn, signUp } = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [tenantName, setTenantName] = useState("");
  const [choices, setChoices] = useState<TenantChoice[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      const found = tenantChoices(err);
      if (found) setChoices(found);
      else setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    void run(() =>
      mode === "register" ? signUp(email, password, tenantName) : signIn(email, password),
    );
  }

  return (
    <main className="mx-auto mt-24 max-w-sm space-y-4 p-4">
      <h1 className="text-2xl font-semibold">StockPilot</h1>
      {choices ? (
        <section className="space-y-2">
          <p>Choose a workspace:</p>
          {choices.map((c) => (
            <button
              key={c.tenant_id}
              className={`${button} block w-full text-left`}
              disabled={busy}
              onClick={() => void run(() => signIn(email, password, c.tenant_id))}
            >
              {c.name} <span className="opacity-70">({c.role})</span>
            </button>
          ))}
        </section>
      ) : (
        <form onSubmit={submit} className="space-y-3">
          <input
            className={input}
            type="email"
            placeholder="Email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
          <input
            className={input}
            type="password"
            placeholder="Password (12+ characters)"
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            required
            minLength={mode === "register" ? 12 : 1}
            maxLength={128}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          {mode === "register" && (
            <input
              className={input}
              placeholder="Company name"
              required
              maxLength={120}
              value={tenantName}
              onChange={(e) => setTenantName(e.target.value)}
            />
          )}
          {error && (
            <p role="alert" className="text-sm text-red-700">
              {error}
            </p>
          )}
          <button className={button} disabled={busy}>
            {mode === "login" ? "Sign in" : "Create account"}
          </button>
          <button
            type="button"
            className="ml-3 text-sm underline"
            onClick={() => setMode(mode === "login" ? "register" : "login")}
          >
            {mode === "login" ? "Need an account?" : "Have an account?"}
          </button>
        </form>
      )}
    </main>
  );
}