import { fileUrl } from "./api";
import { formatPercent } from "./logic";
import type { HistoryRow } from "./types";

const STATUS: Record<string, { label: string; className: string }> = {
  completed: { label: "Completed", className: "bg-emerald-50 text-emerald-700 ring-emerald-200" },
  failed: { label: "Failed", className: "bg-red-50 text-red-700 ring-red-200" },
  stopped: { label: "Stopped", className: "bg-amber-50 text-amber-800 ring-amber-200" },
  running: { label: "Running", className: "bg-brand-50 text-brand-700 ring-brand-200" },
  dry_run: { label: "Dry run", className: "bg-slate-50 text-slate-600 ring-slate-200" },
};

const DOWNLOADS: [file: string, label: string][] = [
  ["evaluation_report.pdf", "PDF"],
  ["evaluation.csv", "CSV"],
  ["evaluation.json", "JSON"],
];

/** Every chatbot test run in data/runs/, newest first. */
export function RunHistory({ rows }: { rows: HistoryRow[] }) {
  if (rows.length === 0) {
    return <p className="text-sm text-slate-500">No runs yet. Finished runs appear here with their reports.</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[46rem] text-left text-sm">
        <thead className="text-xs text-slate-500">
          <tr className="border-b border-slate-200">
            <th scope="col" className="py-2 pr-3 font-medium">Run</th>
            <th scope="col" className="py-2 pr-3 font-medium">Shop</th>
            <th scope="col" className="py-2 pr-3 font-medium">Result</th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">Turns</th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">Pass / partial / fail</th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">Pass rate</th>
            <th scope="col" className="py-2 font-medium">Report</th>
          </tr>
        </thead>
        <tbody className="tabular-nums">
          {rows.map((row) => {
            const status = STATUS[row.status] ?? STATUS.failed;
            const ev = row.evaluation;
            return (
              <tr key={`${row.dataset}/${row.run_id}`} className="border-b border-slate-100 last:border-0 hover:bg-slate-50">
                <td className="py-2 pr-3">
                  <code className="text-xs text-slate-700">{row.run_id}</code>
                </td>
                <td className="py-2 pr-3 text-slate-700">{row.dataset}</td>
                <td className="py-2 pr-3">
                  <span
                    title={row.error ?? undefined}
                    className={`rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${status.className}`}
                  >
                    {status.label}
                  </span>
                </td>
                <td className="py-2 pr-3 text-right text-slate-700">{row.turns}</td>
                <td className="py-2 pr-3 text-right text-slate-700">
                  {ev ? `${ev.pass} / ${ev.partial} / ${ev.fail}` : "–"}
                </td>
                <td className="py-2 pr-3 text-right font-medium text-slate-900">
                  {ev ? formatPercent(ev.pass_rate) : "–"}
                </td>
                <td className="py-2">
                  <span className="flex gap-2 text-xs">
                    {DOWNLOADS.filter(([file]) => row.files[file]).map(([file, label]) => (
                      <a key={file} href={fileUrl(row.files[file], file.endsWith(".pdf"))} target="_blank" rel="noreferrer" className="font-medium text-brand-700 hover:underline">
                        {label}
                      </a>
                    ))}
                    {!DOWNLOADS.some(([file]) => row.files[file]) && row.files["run.log"] && (
                      <a href={fileUrl(row.files["run.log"], true)} target="_blank" rel="noreferrer" className="text-slate-600 hover:underline">
                        log
                      </a>
                    )}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
