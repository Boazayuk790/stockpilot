import { useState } from "react";

import { api, type Me, type Member, type Role } from "./api";
import { useApi } from "./hooks";
import { detailMessage } from "./inventory-api";

const ROLES: Role[] = ["owner", "manager", "staff", "viewer"];

export default function Team({ me }: { me: Me }) {
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const { data: members, failed } = useApi<Member[]>("/tenant/members", reloadKey);
  const isOwner = me.role === "owner";

  async function changeRole(userId: string, role: Role) {
    setError(null);
    try {
      await api(`/tenant/members/${userId}/role`, { method: "PATCH", body: { role } });
      setReloadKey((k) => k + 1);
    } catch (err) {
      setError(detailMessage(err));
    }
  }

  return (
    <section className="space-y-4">
      {(error || failed) && (
        <p role="alert" className="text-sm text-red-700">
          {error ?? "Could not load members."}
        </p>
      )}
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
    </section>
  );
}