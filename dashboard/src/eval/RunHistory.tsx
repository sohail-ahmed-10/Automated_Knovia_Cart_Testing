import { Fragment, useState } from "react";
import { ChevronDownIcon, TrashIcon } from "../components/icons";
import { fileUrl } from "./api";
import { formatPercent } from "./logic";
import { RunFiles } from "./RunFiles";
import type { HistoryRow } from "./types";

/** Runs from before each run kept its own dataset copy (server: <run>/dataset/). */
const NO_DATASET = "Not kept for this run: runs made before the dataset copy was added have none.";
const COLUMNS = 8;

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

interface Props {
  rows: HistoryRow[];
  /** Deletes a run folder on the server; throws the server's reason. */
  onDelete: (dataset: string, runId: string) => Promise<void>;
  /** A job is going: its own run can't be deleted. */
  running: boolean;
}

const rowKey = (row: HistoryRow) => `${row.dataset}/${row.run_id}`;

/** Every chatbot test run in data/runs/, newest first. */
export function RunHistory({ rows, onDelete, running }: Props) {
  const [confirming, setConfirming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [problem, setProblem] = useState<{ key: string; message: string } | null>(null);
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const toggle = (key: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const remove = async (row: HistoryRow) => {
    const key = rowKey(row);
    setDeleting(key);
    setProblem(null);
    try {
      await onDelete(row.dataset, row.run_id);
      setConfirming(null);
    } catch (exc) {
      setProblem({ key, message: exc instanceof Error ? exc.message : String(exc) });
    } finally {
      setDeleting(null);
    }
  };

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
            <th scope="col" className="py-2 pr-3 font-medium">Report</th>
            <th scope="col" className="py-2 text-right font-medium">
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody className="tabular-nums">
          {rows.map((row) => {
            const status = STATUS[row.status] ?? STATUS.failed;
            const ev = row.evaluation;
            const key = rowKey(row);
            const live = running && row.status === "running";
            const expanded = open.has(key);
            const detailId = `run-files-${row.dataset}-${row.run_id}`;
            return (
              <Fragment key={key}>
              <tr
                className={`border-b border-slate-100 ${confirming === key ? "bg-red-50/60" : expanded ? "bg-slate-50" : "hover:bg-slate-50"}`}
              >
                <td className="py-2 pr-3">
                  <button
                    type="button"
                    onClick={() => toggle(key)}
                    aria-expanded={expanded}
                    aria-controls={detailId}
                    title={expanded ? "Hide this run's files" : "Show this run's files"}
                    className="-ml-1 flex items-center gap-1 rounded-md px-1 py-0.5 text-left transition hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-brand-500"
                  >
                    <ChevronDownIcon
                      className={`size-4 shrink-0 text-slate-400 transition-transform motion-reduce:transition-none ${expanded ? "" : "-rotate-90"}`}
                    />
                    <code className="text-xs text-slate-700">{row.run_id}</code>
                  </button>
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
                <td className="py-2 pr-3">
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
                <td className="py-2 text-right">
                  {confirming === key ? (
                    <span className="kc-fade-up inline-flex flex-wrap items-center justify-end gap-2 text-xs">
                      <span className="text-red-800">Delete this run and its files?</span>
                      <button
                        type="button"
                        onClick={() => remove(row)}
                        disabled={deleting === key}
                        className="rounded-md bg-red-600 px-2 py-1 font-medium text-white shadow-sm transition hover:bg-red-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-600 active:translate-y-px disabled:opacity-60"
                      >
                        {deleting === key ? "Deleting…" : "Delete"}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setConfirming(null);
                          setProblem(null);
                        }}
                        disabled={deleting === key}
                        className="rounded-md px-2 py-1 font-medium text-slate-600 ring-1 ring-slate-200 transition hover:bg-white focus-visible:outline-2 focus-visible:outline-brand-500"
                      >
                        Cancel
                      </button>
                    </span>
                  ) : (
                    <button
                      type="button"
                      onClick={() => {
                        setConfirming(key);
                        setProblem(null);
                      }}
                      disabled={live}
                      aria-label={`Delete run ${row.run_id} (${row.dataset})`}
                      title={live ? "This run is still going" : `Delete run ${row.run_id}`}
                      className="rounded-md p-1.5 text-slate-400 transition hover:bg-red-50 hover:text-red-600 focus-visible:outline-2 focus-visible:outline-red-600 disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-slate-400"
                    >
                      <TrashIcon className="size-4" />
                    </button>
                  )}
                  {problem?.key === key && (
                    <p role="alert" className="mt-1 max-w-sm text-left text-xs text-red-700 sm:ml-auto">
                      {problem.message}
                    </p>
                  )}
                </td>
              </tr>
              {expanded && (
                <tr id={detailId} className="border-b border-slate-100 bg-slate-50/60">
                  <td colSpan={COLUMNS} className="px-6 py-4">
                    <RunFiles
                      files={row.files}
                      noDataset={NO_DATASET}
                      className="kc-fade-up"
                    />
                  </td>
                </tr>
              )}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
