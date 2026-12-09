import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertIcon,
  CheckIcon,
  DownloadIcon,
  FileIcon,
  PlayIcon,
  RetryIcon,
  SkipIcon,
  StopIcon,
} from "../components/icons";
import { EVALUATOR_FILES, formatDuration, hashString, runFolderName } from "./logic";
import { BASELINE_HISTORY, DATASETS, DATASET_STAGES, RUN_CONTEXT, STAGES } from "./mockData";
import { PipelineStages } from "./PipelineStages";
import { ResultPanel } from "./ResultPanel";
import { RunHistory } from "./RunHistory";
import { Spinner, StageStatusBadge } from "./StatusBadges";
import { TurnGrid } from "./TurnGrid";
import { Select, type SelectOption } from "./Select";
import type { HistoryRow, RunOptions, StageId } from "./types";
import { RUN_FILES, useDemoRun } from "./useDemoRun";

const START_OPTIONS: SelectOption<RunOptions["startFrom"]>[] = [
  {
    value: "scrape",
    label: "1 · Scrape catalog",
    detail: "Everything: scrape, Q&A, load, chat, evaluate",
    tag: { text: "Full run", tone: "brand" },
  },
  { value: "qa", label: "2 · Q&A file", detail: "Keep the scraped catalog; Q&A onwards" },
  { value: "load", label: "3 · Load catalog", detail: "Dataset is ready; load it and chat" },
  { value: "chat", label: "4 · Chat run", detail: "Catalog already active; chat and evaluate" },
  { value: "evaluate", label: "5 · Evaluate", detail: "Reuse conversation.json; evaluate only" },
];

const DATASET_OPTIONS: SelectOption<string>[] = DATASETS.map((d) => ({
  value: d.id,
  label: d.label,
  detail: `${d.shop} · ${d.products} products · ${
    d.customerTurns ? `${d.customerTurns.length} Q&A turns` : "Q&A generated in stage 2"
  }`,
  tag: d.customerTurns ? undefined : { text: "No qa.txt", tone: "amber" },
}));

/**
 * The evaluation pipeline, one button for the whole run: dataset (Sohail's scraper and Q&A
 * generator) → conversation runner (Kazi) → evaluator results (JSON, CSV, PDF). UI only: a
 * run is simulated in the browser; nothing is sent to the chat UI or the evaluator yet.
 */
export function EvalPipelinePage() {
  const [datasetId, setDatasetId] = useState(DATASETS[0].id);
  const dataset = DATASETS.find((d) => d.id === datasetId) ?? DATASETS[0];
  const [delaySeconds, setDelaySeconds] = useState(3);
  const [startFrom, setStartFrom] = useState<RunOptions["startFrom"]>("scrape");
  const [selectedStage, setSelectedStage] = useState<StageId>("chat");
  const [selectedTurn, setSelectedTurn] = useState<number | null>(null);
  const [history, setHistory] = useState<HistoryRow[]>([BASELINE_HISTORY]);
  const [conversationId, setConversationId] = useState<string | null>(null);

  const { state, start, stop, reset } = useDemoRun(dataset);
  const running = state.status === "running";
  const runId = state.startedAt ? runFolderName(state.startedAt, RUN_CONTEXT.commit) : null;
  const runPath = `data/runs/${dataset.id}/${runId ?? "<date_time_commit>"}/`;

  // Follow the stage that is running, so its details and log are in view.
  const runningStage = (Object.keys(state.stages) as StageId[]).find(
    (id) => state.stages[id].status === "running" || state.stages[id].status === "failed",
  );
  useEffect(() => {
    if (runningStage) setSelectedStage(runningStage);
  }, [runningStage]);

  // The previous run of the same shop, to compare with.
  const baseline = useMemo(
    () => history.find((row) => row.shop === dataset.shop && row.id !== runId)?.summary ?? null,
    [history, dataset.shop, runId],
  );

  // A finished run is added to the history once.
  const recorded = useRef<string | null>(null);
  useEffect(() => {
    if (state.status !== "completed" || !state.summary || !runId || recorded.current === runId) return;
    recorded.current = runId;
    const summary = state.summary;
    setHistory((rows) => [
      {
        id: runId,
        date: runId.slice(0, 10),
        shop: dataset.shop,
        source: "demo",
        ref: RUN_CONTEXT.commit,
        summary,
      },
      ...rows,
    ]);
  }, [state.status, state.summary, runId, dataset.shop]);

  const onStart = () => {
    setSelectedTurn(null);
    setConversationId(`knovia_demo${hashString(String(Date.now())).toString(16)}`);
    start({ datasetId, delaySeconds, startFrom });
  };

  const onReset = () => {
    setSelectedTurn(null);
    setConversationId(null);
    reset();
  };

  const stageDef = STAGES.find((s) => s.id === selectedStage) ?? STAGES[0];
  const stageState = state.stages[selectedStage];
  const stageLog = state.log.filter((line) => line.stage === selectedStage);

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center gap-3 border-b border-slate-200 bg-white/80 px-4 py-3 backdrop-blur">
        <img src="/favicon.svg" alt="" className="size-8" />
        <div className="min-w-0 flex-1">
          <h1 className="truncate font-semibold text-slate-900">Knovia Cart · Evaluation pipeline</h1>
          <p className="truncate text-xs text-slate-500">
            Shop → dataset → chat run → evaluator → results · #661550
          </p>
        </div>
        <span className="hidden items-center gap-1.5 rounded-full bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-800 ring-1 ring-amber-200 sm:inline-flex">
          <AlertIcon className="size-3.5" />
          Demo: runner not connected
        </span>
      </header>

      <main className="flex-1 overflow-y-auto">
        <div className="mx-auto max-w-7xl space-y-6 px-4 py-6">
          {/* Run setup */}
          <Card
            title="New run"
            subtitle="One button runs everything: Sohail's dataset steps, then the Knovia Cart chat UI driven by Playwright, then the evaluator. Results come back as JSON, CSV and PDF."
          >
            <div className="grid gap-4 md:grid-cols-3">
              <Field label="Dataset" htmlFor="eval-dataset">
                <Select
                  id="eval-dataset"
                  value={datasetId}
                  options={DATASET_OPTIONS}
                  disabled={running}
                  onChange={setDatasetId}
                  aria-describedby="eval-dataset-hint"
                />
                <p id="eval-dataset-hint" className="mt-1 text-xs text-slate-500">
                  {dataset.products} products · {dataset.variants.toLocaleString()} variants ·{" "}
                  {dataset.customerTurns ? (
                    `${dataset.customerTurns.length} Q&A turns`
                  ) : (
                    <span className="font-medium text-amber-800">no qa.txt yet (stage 2 generates it)</span>
                  )}
                </p>
              </Field>

              <Field label="Wait between turns" htmlFor="eval-delay">
                <Stepper
                  id="eval-delay"
                  value={delaySeconds}
                  min={0}
                  max={30}
                  unit="s"
                  disabled={running}
                  onChange={setDelaySeconds}
                />
                <p className="mt-1 text-xs text-slate-500">3–5 s keeps us under the Gemini rate limit.</p>
              </Field>

              <Field label="Start from" htmlFor="eval-start">
                <Select
                  id="eval-start"
                  value={startFrom}
                  options={START_OPTIONS}
                  disabled={running}
                  onChange={setStartFrom}
                />
                <p className="mt-1 text-xs text-slate-500">
                  Stage 1 = the full run. Later starts reuse the earlier files.
                </p>
              </Field>
            </div>

            <div className="mt-5 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-4">
              {running ? (
                <button
                  type="button"
                  onClick={stop}
                  className="kc-fade-up flex items-center gap-2 rounded-lg border border-red-200 bg-white px-4 py-2 text-sm font-medium text-red-700 transition hover:border-red-300 hover:bg-red-50 active:scale-95"
                >
                  <StopIcon className="size-4" />
                  Stop run
                </button>
              ) : (
                <button
                  type="button"
                  onClick={onStart}
                  className="group flex items-center gap-2 rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white shadow-sm transition hover:bg-brand-700 hover:shadow-md active:scale-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-600"
                >
                  <PlayIcon className="size-4 transition-transform group-hover:translate-x-0.5" />
                  {state.status === "idle" ? "Start run" : "Run again"}
                </button>
              )}
              {!running && state.status !== "idle" && (
                <button
                  type="button"
                  onClick={onReset}
                  className="group flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-slate-600 transition hover:bg-slate-100 active:scale-95"
                >
                  <RetryIcon className="size-4 transition-transform duration-300 group-hover:-rotate-90" />
                  Reset
                </button>
              )}
              <RunStatusLine status={state.status} clock={state.clock} />
            </div>
          </Card>

          {/* Pipeline */}
          <Card title="Pipeline" subtitle="Click a stage for its input, output and log.">
            <PipelineStages stages={state.stages} selected={selectedStage} onSelect={setSelectedStage} />
          </Card>

          <div className="grid gap-6 lg:grid-cols-3">
            <div className="space-y-6 lg:col-span-2">
              <Card
                title="Conversation"
                subtitle={
                  state.customerTurns
                    ? "Customer lines from qa.txt, typed one by one into the chat UI (Playwright)."
                    : undefined
                }
              >
                {state.customerTurns ? (
                  <TurnGrid
                    customerTurns={state.customerTurns}
                    turns={state.turns}
                    activeTurn={state.activeTurn}
                    selected={selectedTurn}
                    onSelect={(index) => setSelectedTurn(index === selectedTurn ? null : index)}
                    running={running}
                  />
                ) : (
                  <div className="flex items-start gap-3 rounded-xl bg-amber-50 px-4 py-3 text-sm text-amber-900">
                    <AlertIcon className="mt-0.5 size-4 shrink-0" />
                    <p>
                      <span className="font-medium">No Q&A file for {dataset.shop} yet.</span> Stage 2 generates{" "}
                      <code>datasets/{dataset.id}/qa.txt</code> from the catalog when the run starts from stage 1
                      or 2. Its turns appear here once it is written.
                    </p>
                  </div>
                )}
              </Card>

              <Card title="Results" subtitle="From the local evaluator, compared with the previous run.">
                {state.summary ? (
                  <ResultPanel summary={state.summary} baseline={baseline} source={state.outcomesSource} />
                ) : (
                  <p className="text-sm text-slate-500">
                    {running
                      ? "Results appear when the evaluator has finished."
                      : "Start a run to see pass / partial / fail, the pass rate and the average score."}
                  </p>
                )}
                <EvaluatorFiles
                  ready={state.stages.evaluate.status === "done"}
                  folder={runPath}
                />
              </Card>
            </div>

            <div className="space-y-6">
              <Card
                title={`${stageDef.step} · ${stageDef.title}`}
                action={<StageStatusBadge status={stageState.status} />}
              >
                <dl key={selectedStage} className="kc-fade-up space-y-2.5 text-sm">
                  <Detail label="Input">
                    <code className="text-slate-800">{stageDef.input}</code>
                  </Detail>
                  <Detail label="Output">
                    <code className="text-slate-800">{stageDef.output}</code>
                  </Detail>
                  <Detail label="How">{stageDef.how}</Detail>
                  {stageState.startedAt !== undefined && stageState.endedAt !== undefined && (
                    <Detail label="Took">{formatDuration(stageState.endedAt - stageState.startedAt)}</Detail>
                  )}
                </dl>
                {stageState.error && (
                  <p role="alert" className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800">
                    {stageState.error}
                  </p>
                )}
                {DATASET_STAGES.has(selectedStage) && (
                  <p className="mt-3 text-xs text-slate-500">
                    Sohail's scripts (his branch), called by the same Start run button.
                  </p>
                )}
                {stageLog.length > 0 && (
                  <ol className="mt-3 max-h-48 space-y-1 overflow-y-auto border-t border-slate-100 pt-3 font-mono text-xs">
                    {stageLog.map((line, index) => (
                      <li
                        key={index}
                        className={`kc-fade-up ${
                          line.tone === "error"
                            ? "text-red-700"
                            : line.tone === "ok"
                              ? "text-emerald-700"
                              : "text-slate-600"
                        }`}
                      >
                        <span className="text-slate-400 tabular-nums">{clockLabel(line.at)}</span> {line.text}
                      </li>
                    ))}
                  </ol>
                )}
              </Card>

              <Card title="Run folder" subtitle="Every stage writes its own file.">
                <code className="block rounded-lg bg-slate-50 px-3 py-2 text-xs break-all text-slate-700 ring-1 ring-slate-200">
                  {runPath}
                </code>
                <ul className="mt-3 space-y-1.5 text-sm">
                  {RUN_FILES.map((file) => {
                    const fileState = state.files[file];
                    return (
                      <li key={file} className="flex items-center gap-2">
                        {fileState === "written" ? (
                          <span key="written" className="kc-pop">
                            <CheckIcon className="size-4 text-emerald-600" aria-label="written" />
                          </span>
                        ) : fileState === "reused" ? (
                          <SkipIcon className="size-4 text-slate-400" aria-label="reused" />
                        ) : (
                          <FileIcon className="size-4 text-slate-300" aria-label="not written yet" />
                        )}
                        <code className={`transition-colors duration-300 ${fileState ? "text-slate-800" : "text-slate-400"}`}>
                          {file}
                        </code>
                        {fileState === "reused" && <span className="text-xs text-slate-400">reused</span>}
                      </li>
                    );
                  })}
                </ul>
                <dl className="mt-4 space-y-1.5 border-t border-slate-100 pt-3 text-xs">
                  <Meta label="Chat UI" value={`${RUN_CONTEXT.chatUiBranch} @ ${RUN_CONTEXT.commit}`} />
                  <Meta label="Runner" value={RUN_CONTEXT.runnerBranch} />
                  <Meta label="Model" value={RUN_CONTEXT.model} />
                  <Meta label="Conversation" value={conversationId ?? "–"} />
                  <Meta
                    label="Thresholds"
                    value={`pass ≥ ${RUN_CONTEXT.evaluatorThresholds.pass} · partial ≥ ${RUN_CONTEXT.evaluatorThresholds.partial}`}
                  />
                </dl>
              </Card>
            </div>
          </div>

          <Card title="Run history" subtitle="Newest first. Demo runs stay in this tab only.">
            <RunHistory rows={history} />
          </Card>
        </div>
      </main>
    </div>
  );
}

const FILE_FORMATS: Record<(typeof EVALUATOR_FILES)[number], { label: string; hint: string }> = {
  "evaluation_report.pdf": { label: "PDF", hint: "Report to share" },
  "evaluation.csv": { label: "CSV", hint: "One row per turn, for Excel" },
  "evaluation.json": { label: "JSON", hint: "Everything; read by the Report stage" },
};

/** The three files the evaluator gives back. Download buttons stay off until connected. */
function EvaluatorFiles({ ready, folder }: { ready: boolean; folder: string }) {
  const order = ["evaluation_report.pdf", "evaluation.csv", "evaluation.json"] as const;
  return (
    <div className="mt-5 border-t border-slate-100 pt-4">
      <p className="text-sm font-medium text-slate-700">Evaluator results</p>
      <ul className="mt-2 grid gap-2 sm:grid-cols-3">
        {order.map((file) => (
          <li
            key={file}
            className={`flex items-center gap-3 rounded-xl px-3 py-2.5 ring-1 ${
              ready ? "bg-white ring-slate-200" : "bg-slate-50 ring-slate-100"
            }`}
          >
            <span
              className={`rounded-md px-1.5 py-0.5 text-[11px] font-semibold ${
                ready ? "bg-brand-50 text-brand-700" : "bg-slate-100 text-slate-400"
              }`}
            >
              {FILE_FORMATS[file].label}
            </span>
            <span className="min-w-0 flex-1">
              <code className={`block truncate text-xs ${ready ? "text-slate-800" : "text-slate-400"}`}>{file}</code>
              <span className="block text-[11px] text-slate-500">{FILE_FORMATS[file].hint}</span>
            </span>
            <button
              type="button"
              disabled
              title={ready ? "Demo: no real file yet (available once the runner is connected)" : "Not written yet"}
              className="rounded-md p-1.5 text-slate-400 disabled:cursor-not-allowed"
              aria-label={`Download ${file}`}
            >
              <DownloadIcon className="size-4" />
            </button>
          </li>
        ))}
      </ul>
      <p className="mt-2 text-xs text-slate-500">
        {ready ? (
          <>
            Saved in <code className="break-all">{folder}</code>. Demo: no real files yet.
          </>
        ) : (
          "Downloaded from the evaluator site at the end of stage 5."
        )}
      </p>
    </div>
  );
}

/** − value + control in the same style as the dropdowns (no browser number spinner). */
function Stepper(props: {
  id: string;
  value: number;
  min: number;
  max: number;
  unit: string;
  disabled?: boolean;
  onChange: (value: number) => void;
}) {
  const { value, min, max, disabled, onChange } = props;
  const stepButton =
    "flex w-10 items-center justify-center text-lg leading-none text-slate-500 transition hover:bg-brand-50 hover:text-brand-700 active:scale-90 disabled:cursor-not-allowed disabled:text-slate-300 disabled:hover:bg-transparent focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-brand-500";
  return (
    <div
      className={`flex h-[38px] w-full max-w-[12rem] overflow-hidden rounded-lg border bg-white shadow-sm transition focus-within:border-brand-500 focus-within:ring-2 focus-within:ring-brand-200 ${
        disabled ? "border-slate-300 bg-slate-50 shadow-none" : "border-slate-300 hover:border-brand-500"
      }`}
    >
      <button
        type="button"
        className={stepButton}
        disabled={disabled || value <= min}
        onClick={() => onChange(clamp(value - 1, min, max))}
        aria-label="One second less"
      >
        −
      </button>
      <label className="flex flex-1 items-center justify-center gap-1 border-x border-slate-200">
        <input
          id={props.id}
          type="text"
          inputMode="numeric"
          value={value}
          disabled={disabled}
          onChange={(event) => onChange(clamp(Number(event.target.value.replace(/\D/g, "")), min, max))}
          onKeyDown={(event) => {
            if (event.key === "ArrowUp") onChange(clamp(value + 1, min, max));
            if (event.key === "ArrowDown") onChange(clamp(value - 1, min, max));
          }}
          className="w-8 bg-transparent text-right text-sm font-medium text-slate-800 tabular-nums focus:outline-none disabled:text-slate-400"
        />
        <span className="text-sm text-slate-500">{props.unit}</span>
      </label>
      <button
        type="button"
        className={stepButton}
        disabled={disabled || value >= max}
        onClick={() => onChange(clamp(value + 1, min, max))}
        aria-label="One second more"
      >
        +
      </button>
    </div>
  );
}

function Card(props: { title: string; subtitle?: string; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="mb-4 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="font-semibold text-slate-900">{props.title}</h2>
          {props.subtitle && <p className="text-sm text-slate-500">{props.subtitle}</p>}
        </div>
        {props.action}
      </div>
      {props.children}
    </section>
  );
}

function Field(props: { label: string; htmlFor?: string; children: ReactNode }) {
  return (
    <div>
      {props.htmlFor ? (
        <label htmlFor={props.htmlFor} className="mb-1.5 block text-sm font-medium text-slate-700">
          {props.label}
        </label>
      ) : (
        <p className="mb-1.5 text-sm font-medium text-slate-700">{props.label}</p>
      )}
      {props.children}
    </div>
  );
}

function Detail(props: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[4.5rem_1fr] gap-2">
      <dt className="text-slate-500">{props.label}</dt>
      <dd className="min-w-0 break-words text-slate-700">{props.children}</dd>
    </div>
  );
}

function Meta({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[5.5rem_1fr] gap-2">
      <dt className="text-slate-500">{label}</dt>
      <dd className="min-w-0 font-mono break-all text-slate-700">{value}</dd>
    </div>
  );
}

function RunStatusLine({ status, clock }: { status: string; clock: number }) {
  const text: Record<string, string> = {
    idle: "No run yet.",
    running: `Running… ${formatDuration(clock)} (simulated time)`,
    completed: `Completed in ${formatDuration(clock)} (simulated time).`,
    failed: "Failed. See the stage marked Failed.",
    stopped: "Stopped.",
  };
  return (
    <p
      key={status}
      role="status"
      aria-live="polite"
      className={`kc-fade-up flex items-center gap-2 text-sm ${
        status === "failed" ? "text-red-700" : status === "completed" ? "text-emerald-700" : "text-slate-600"
      }`}
    >
      {status === "running" && <Spinner />}
      {text[status]}
    </p>
  );
}

function clockLabel(ms: number): string {
  const total = Math.floor(ms / 1000);
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

function clamp(value: number, min: number, max: number): number {
  return Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : min;
}
