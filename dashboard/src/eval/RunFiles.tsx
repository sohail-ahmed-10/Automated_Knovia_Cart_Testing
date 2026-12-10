import { DownloadIcon } from "../components/icons";
import { fileUrl } from "./api";

/** Dataset labels, as the server names them (server/jobs.py: _dataset_copies). */
export const DATASET_FILES = ["Catalog CSV", "Q&A file", "Raw scrape", "Raw scrape (variants)", "Upload screenshot"];

/** Runner files: file name in the run folder → label. */
export const RESULT_FILES: [file: string, label: string][] = [
  ["evaluation_report.pdf", "Evaluation report (PDF)"],
  ["evaluation.csv", "Evaluation (CSV)"],
  ["evaluation.json", "Evaluation (JSON)"],
  ["summary.md", "Summary"],
  ["summary.json", "Summary (JSON)"],
  ["conversation.json", "Conversation (JSON)"],
  ["answer_key.txt", "Answer key (Q&A used)"],
  ["run.log", "Runner log"],
];

interface Props {
  /** Label → path under data/. */
  files: Record<string, string>;
  /** Shown in the Dataset column when the run has no dataset files (null: hide the column). */
  noDataset?: string | null;
  className?: string;
}

/** A run's files in two lists, Test results and Dataset: open in the browser or download. */
export function RunFiles({ files, noDataset = null, className = "" }: Props) {
  const dataset = DATASET_FILES.filter((name) => files[name]).map((name) => [name, name] as [string, string]);
  const results = RESULT_FILES.filter(([name]) => files[name]);
  if (dataset.length + results.length === 0 && !noDataset) return null;
  const list = (title: string, items: [string, string][], empty: string | null) =>
    (items.length > 0 || empty) && (
      <div>
        <p className="mb-1.5 text-xs font-medium tracking-wide text-slate-500 uppercase">{title}</p>
        {items.length === 0 ? (
          <p className="text-sm text-slate-500">{empty}</p>
        ) : (
          <ul className="space-y-1">
            {items.map(([key, label]) => (
              <li key={key} className="flex items-center gap-2 text-sm">
                <a href={fileUrl(files[key], true)} target="_blank" rel="noreferrer" className="min-w-0 flex-1 truncate text-brand-700 hover:underline" title={files[key]}>
                  {label}
                </a>
                <a href={fileUrl(files[key])} className="rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-800" aria-label={`Download ${label}`}>
                  <DownloadIcon className="size-4" />
                </a>
              </li>
            ))}
          </ul>
        )}
      </div>
    );
  return (
    <div className={`grid gap-4 sm:grid-cols-2 ${className}`}>
      {list("Test results", results, noDataset ? "No result files in this run." : null)}
      {list("Dataset", dataset, noDataset)}
    </div>
  );
}
