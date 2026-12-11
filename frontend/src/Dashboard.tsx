import { useState } from "react";

import type { Me } from "./api";
import { useAuth } from "./auth-context";
import Alerts from "./Alerts";
import Inventory from "./Inventory";
import Locations from "./Locations";
import Products from "./Products";
import { atLeast } from "./roles";
import Team from "./Team";

type Tab = "inventory" | "alerts" | "products" | "locations" | "team";
const LABELS: Record<Tab, string> = {
  inventory: "Inventory",
  alerts: "Alerts",
  products: "Products",
  locations: "Locations",
  team: "Team",
};

export default function Dashboard({ me }: { me: Me }) {
  const { signOut } = useAuth();
  const [tab, setTab] = useState<Tab>("inventory");
  const tabs: Tab[] = atLeast(me.role, "manager")
    ? ["inventory", "alerts", "products", "locations", "team"]
    : ["inventory", "alerts", "products", "locations"];

  return (
    <main className="mx-auto mt-8 max-w-4xl space-y-6 p-4">
      <header className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">StockPilot</h1>
        <div className="flex items-center gap-4 text-sm">
          <span>
            Signed in as <strong>{me.role}</strong>
          </span>
          <button className="underline" onClick={() => void signOut()}>
            Sign out
          </button>
        </div>
      </header>
      <nav className="flex gap-2 border-b" aria-label="Sections">
        {tabs.map((t) => (
          <button
            key={t}
            aria-current={tab === t ? "page" : undefined}
            className={`px-3 py-2 ${tab === t ? "border-b-2 border-slate-900 font-medium" : "text-slate-600"}`}
            onClick={() => setTab(t)}
          >
            {LABELS[t]}
          </button>
        ))}
      </nav>
      {tab === "inventory" && <Inventory me={me} />}
      {tab === "alerts" && <Alerts me={me} />}
      {tab === "products" && <Products me={me} />}
      {tab === "locations" && <Locations me={me} />}
      {tab === "team" && <Team me={me} />}
    </main>
  );
}