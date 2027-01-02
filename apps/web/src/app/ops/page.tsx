import Link from "next/link";
import { OpsIncidentsPanel } from "@/components/OpsIncidentsPanel";

export default function OpsPage() {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="flex items-center justify-between border-b border-slate-800 px-6 py-3">
        <span className="text-sm font-semibold text-slate-100">Nexus Ops Console</span>
        <Link
          href="/"
          className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1 text-xs text-slate-200 hover:bg-slate-800"
        >
          Back to Workspace
        </Link>
      </header>
      <OpsIncidentsPanel />
    </div>
  );
}
