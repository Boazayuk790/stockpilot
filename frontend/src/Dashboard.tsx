import { useEffect, useState } from "react";

import { api, type Me, type Member, type Role } from "./api";
import { useAuth } from "./auth-context";

const ROLES: Role[] = ["owner", "manager", "staff", "viewer"];

export default function Dashboard({ me }: { me: Me }) {
  const { signOut } = useAuth();
  const [members, setMembers] = useState<Member[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const canList = me.role === "owner" || me.role === "manager";
  const isOwner = me.role === "owner";

  useEffect(() => {
    if (!canList) return;
    let cancelled = false;
    api<Member[]>("/tenant/members")
      .then((data) => {
        if (!cancelled) setMembers(data);
      })
      .catch(() => {
        if (!cancelled) setError("Could not load members.");
      });
    return () => {
      cancelled = true;
    };
  }, [canList, reloadKey]);

  async function changeRole(userId: string, role: Role) {
    setError(null);
    try {
      await api(`/tenant/members/${userId}/role`, { method: "PATCH", body: { role } });
      setReloadKey((k) => k + 1);
    } catch {
      setError("Could not change that role.");
    }
  }

  return (
    <main className="mx-auto mt-12 max-w-2xl space-y-6 p-4">
      <header className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">StockPilot</h1>
        <button className="text-sm underline" onClick={() => void signOut()}>
          Sign out
        </button>
      </header>
      <p>
        Signed in as <strong>{me.role}</strong>
      </p>
      {error && (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      )}
      {canList ? (
        <table className="w-full text-left">
          <thead>
            <tr className="border-b">
              <th className="py-2">Email</th>
              <th>Role</th>
            </tr>
          </thead>
          <tbody>
            {members?.map((m) => (
              <tr key={m.user_id} className="border-b">
                <td className="py-2">{m.email}</td>
                <td>
                  {isOwner && m.user_id !== me.user_id ? (
                    <select
                      value={m.role}
                      onChange={(e) => void changeRole(m.user_id, e.target.value as Role)}
                    >
                      {ROLES.map((r) => (
                        <option key={r}>{r}</option>
                      ))}
                    </select>
                  ) : (
                    m.role
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="text-slate-600">Your role does not include the member list.</p>
      )}
    </main>
  );
}