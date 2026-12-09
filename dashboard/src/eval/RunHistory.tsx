import { formatPercent } from "./logic";
import type { HistoryRow } from "./types";

/** Past runs, newest first. Today only the manual 2026-12-08 run is real. */
export function RunHistory({ rows }: { rows: HistoryRow[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[44rem] text-left text-sm">
        <thead className="text-xs text-slate-500">
          <tr className="border-b border-slate-200">
            <th scope="col" className="py-2 pr-3 font-medium">Run</th>
            <th scope="col" className="py-2 pr-3 font-medium">Shop</th>
            <th scope="col" className="py-2 pr-3 font-medium">Source</th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">Turns</th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">Pass</th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">Partial</th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">Fail</th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">Pass rate</th>
            <th scope="col" className="py-2 text-right font-medium">Avg score</th>
          </tr>
        </thead>
        <tbody className="tabular-nums">
          {rows.map((row) => (
            <tr
              key={row.id}
              className="kc-fade-up border-b border-slate-100 transition-colors last:border-0 hover:bg-slate-50"
            >
              <td className="py-2 pr-3">
                <span className="block text-slate-900">{row.date}</span>
                <code className="text-[11px] text-slate-500">{row.ref}</code>
              </td>
              <td className="py-2 pr-3 text-slate-700">{row.shop}</td>
              <td className="py-2 pr-3">
                <span
                  className={`rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${
                    row.source === "manual"
                      ? "bg-slate-50 text-slate-700 ring-slate-200"
                      : "bg-amber-50 text-amber-800 ring-amber-200"
                  }`}
                >
                  {row.source === "manual" ? "Manual (real)" : "Demo"}
                </span>
              </td>
              <td className="py-2 pr-3 text-right text-slate-700">{row.summary.turns}</td>
              <td className="py-2 pr-3 text-right text-slate-700">{row.summary.pass}</td>
              <td className="py-2 pr-3 text-right text-slate-700">{row.summary.partial}</td>
              <td className="py-2 pr-3 text-right text-slate-700">{row.summary.fail}</td>
              <td className="py-2 pr-3 text-right font-medium text-slate-900">
                {formatPercent(row.summary.passRate)}
              </td>
              <td className="py-2 text-right text-slate-700">{row.summary.avgScore.toFixed(2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
