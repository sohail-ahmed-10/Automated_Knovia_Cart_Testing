import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { AlertIcon, CheckIcon, DownloadIcon, ExternalLinkIcon, PlayIcon, StopIcon, XIcon } from "../components/icons";
import { fileUrl, usePipeline } from "./api";
import {
  STAGES,
  STAGE_BY_ID,
  activeTurnIndex,
  currentStage,
  defaultShopIndex,
  documentTitle,
  evalPercent,
  formatDuration,
  formatPercent,
  parseUrls,
  stagesDone,
} from "./logic";
import { EvalProgressPanel } from "./EvalProgressPanel";
import { PipelineStages } from "./PipelineStages";
import { ResultPanel } from "./ResultPanel";
import { RunHistory } from "./RunHistory";
import { Spinner } from "./StatusBadges";
import { TurnGrid } from "./TurnGrid";
import type { Job, ShopRun, StageId, Status } from "./types";

const URLS_KEY = "kc-pipeline-urls";

/**
 * The whole pipeline on one page. Each shop URL goes through seven stages: scrape, format,
 * Q&A file, activate the catalog in the chat app, chat, evaluate, report. Then the next URL.
 */
export function EvalPipelinePage() {
  const { job, status, history, error, start, stop, deleteRun } = usePipeline();
  const running = job?.status === "running";

  return (
    <div className="flex h-full flex-col">
      <header className="flex flex-wrap items-center gap-3 border-b border-slate-200 bg-white/80 px-4 py-3 backdrop-blur">
        <img src="/favicon.svg" alt="" className="size-8" />
        <div className="min-w-0 flex-1">
          <h1 className="truncate font-semibold text-slate-900">Knovia Cart · Test pipeline</h1>
          <p className="truncate text-xs text-slate-500">Shop URL → dataset → catalog in the chat app → chat → evaluator → report</p>
        </div>
        <ServiceChips status={status} />
      </header>

      <main className="flex-1 overflow-y-auto">
        <div className="mx-auto max-w-7xl space-y-6 px-4 py-6">
          {error && <Banner tone="error">{error}</Banner>}
          <NewRun running={running} status={status} start={start} stop={stop} stopping={!!job?.stop_requested} />
          {job && <JobView job={job} evaluatorUrl={status?.evaluator.url ?? null} />}
          <Card title="Run history" subtitle="Every chatbot test, newest first, with the evaluator's report.">
            <RunHistory rows={history} onDelete={deleteRun} running={running} />
          </Card>
        </div>
      </main>
    </div>
  );
}

// --- services -----------------------------------------------------------------------------

function ServiceChips({ status }: { status: Status | null }) {
  if (!status) return null;
  const { chat, gemini, evaluator } = status;
  return (
    <ul className="flex flex-wrap gap-2 text-xs">
      <Chip
        ok={chat.reachable}
        label={chat.reachable ? `Chat app: ${chat.catalog_active ? `${chat.products} products active` : "no catalog"}` : "Chat app: offline"}
        title={`${chat.ui_url} (API ${chat.api_url})`}
      />
      <Chip
        ok={gemini.configured}
        warn={!gemini.configured}
        label={gemini.configured ? `Q&A: Gemini (${gemini.model})` : "Q&A: offline generator"}
        title={gemini.configured ? "GEMINI_API_KEY is set in Automate_upto_catalog/.env" : "No GEMINI_API_KEY in Automate_upto_catalog/.env: Q&A files come from the offline generator"}
      />
      <Chip
        ok={evaluator.configured && evaluator.reachable}
        label={!evaluator.configured ? "Evaluator: not set" : evaluator.reachable ? "Evaluator: ready" : "Evaluator: unreachable"}
        title={evaluator.url ? `Open the evaluator: ${evaluator.url}` : "Set KC_EVALUATOR_URL in runner/.env"}
        href={evaluator.url ?? undefined}
      />
    </ul>
  );
}

function Chip({ ok, warn, label, title, href }: { ok: boolean; warn?: boolean; label: string; title: string; href?: string }) {
  const tone = ok
    ? "bg-emerald-50 text-emerald-700 ring-emerald-200"
    : warn
      ? "bg-amber-50 text-amber-800 ring-amber-200"
      : "bg-red-50 text-red-700 ring-red-200";
  const Icon = ok ? CheckIcon : warn ? AlertIcon : XIcon;
  const body = (
    <>
      <Icon className="size-3.5" />
      {label}
      {href && <ExternalLinkIcon className="size-3 opacity-70" />}
    </>
  );
  const chip = `inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 font-medium ring-1 ${tone}`;
  return (
    <li title={title} className={href ? undefined : chip}>
      {href ? (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          className={`${chip} transition hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-500`}
        >
          {body}
        </a>
      ) : (
        body
      )}
    </li>
  );
}

// --- starting a run -----------------------------------------------------------------------

function NewRun(props: {
  running: boolean;
  stopping: boolean;
  status: Status | null;
  start: ReturnType<typeof usePipeline>["start"];
  stop: ReturnType<typeof usePipeline>["stop"];
}) {
  const { running, status } = props;
  const [text, setText] = useState(() => localStorage.getItem(URLS_KEY) ?? "");
  const [maxProducts, setMaxProducts] = useState(200);
  const [turns, setTurns] = useState("");
  const [headed, setHeaded] = useState(false);
  const [newQa, setNewQa] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const urls = parseUrls(text);

  useEffect(() => localStorage.setItem(URLS_KEY, text), [text]);

  const onStart = async () => {
    setProblem(null);
    try {
      await props.start(urls, {
        max_products: maxProducts,
        turns: turns ? Number(turns) : null,
        headed,
        new_qa: newQa,
      });
    } catch (exc) {
      setProblem(exc instanceof Error ? exc.message : String(exc));
    }
  };

  return (
    <Card
      title="Test shops"
      subtitle="Paste one shop URL per line. Each shop goes through all 7 steps below, then the next shop starts."
    >
      <div className="grid gap-5 lg:grid-cols-[1fr_18rem]">
        <div>
          <label htmlFor="urls" className="mb-1.5 block text-sm font-medium text-slate-700">
            Shop URLs <span className="font-normal text-slate-500">(Shopify shops)</span>
          </label>
          <textarea
            id="urls"
            value={text}
            onChange={(e) => setText(e.target.value)}
            disabled={running}
            rows={4}
            placeholder={"https://kurand.jp\nhttps://kanademono.design"}
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 font-mono text-sm shadow-sm focus:border-brand-500 focus:ring-2 focus:ring-brand-200 focus:outline-none disabled:bg-slate-50 disabled:text-slate-500"
          />
          <p className="mt-1 text-xs text-slate-500">
            {urls.length === 0 ? "No URLs yet." : `${urls.length} shop${urls.length > 1 ? "s" : ""}, run one after another.`}
          </p>
        </div>

        <fieldset disabled={running} className="space-y-3 text-sm">
          <legend className="mb-1.5 text-sm font-medium text-slate-700">Options</legend>
          <NumberField label="Products per shop" value={String(maxProducts)} onChange={(v) => setMaxProducts(Number(v) || 1)} hint="at most" />
          <NumberField label="Questions to ask" value={turns} placeholder="all" onChange={setTurns} hint="first N; empty = all" />
          <Check checked={newQa} onChange={setNewQa} label="Write a new Q&A file" hint="otherwise a Q&A file that still fits the catalog is kept" />
          <Check checked={headed} onChange={setHeaded} label="Show the browser" hint="watch the upload and the chat" />
        </fieldset>
      </div>

      <SetupNotes status={status} />

      <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-4">
        {running ? (
          <button
            type="button"
            onClick={() => props.stop().catch((e) => setProblem(String(e.message ?? e)))}
            disabled={props.stopping}
            className="flex items-center gap-2 rounded-lg border border-red-200 bg-white px-4 py-2 text-sm font-medium text-red-700 transition hover:bg-red-50 active:scale-95 disabled:opacity-60"
          >
            <StopIcon className="size-4" />
            {props.stopping ? "Stopping…" : "Stop"}
          </button>
        ) : (
          <button
            type="button"
            onClick={onStart}
            disabled={urls.length === 0}
            className="group flex items-center gap-2 rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white shadow-sm transition hover:bg-brand-700 active:scale-95 disabled:cursor-not-allowed disabled:bg-slate-300"
          >
            <PlayIcon className="size-4 transition-transform group-hover:translate-x-0.5" />
            Start
          </button>
        )}
        {problem && <p role="alert" className="text-sm text-red-700">{problem}</p>}
        {props.stopping && <p className="text-sm text-slate-600">The current step finishes, then the run stops.</p>}
      </div>
    </Card>
  );
}

function SetupNotes({ status }: { status: Status | null }) {
  if (!status) return null;
  const notes: ReactNode[] = [];
  if (!status.chat.reachable) {
    notes.push(
      <>
        The chat app is not running (<code>{status.chat.api_url}</code>). Start it first: step 4 uploads the catalog and
        step 5 chats in it.
      </>,
    );
  }
  if (!status.evaluator.configured) {
    notes.push(
      <>
        No evaluator address: runs stop after step 5 (Chat). Add <code>KC_EVALUATOR_URL=http://…:8090</code> to{" "}
        <code>runner/.env</code>.
      </>,
    );
  } else if (!status.evaluator.reachable) {
    notes.push(<>The evaluator at <code>{status.evaluator.url}</code> does not answer: step 6 will fail.</>);
  }
  if (notes.length === 0) return null;
  return (
    <ul className="mt-4 space-y-2">
      {notes.map((note, i) => (
        <li key={i}>
          <Banner tone="warn">{note}</Banner>
        </li>
      ))}
    </ul>
  );
}

// --- one job ------------------------------------------------------------------------------

function JobView({ job, evaluatorUrl }: { job: Job; evaluatorUrl: string | null }) {
  const running = job.status === "running";
  const [picked, setPicked] = useState<number | null>(null);
  const [stageFilter, setStageFilter] = useState<StageId | null>(null);
  const [selectedTurn, setSelectedTurn] = useState<number | null>(null);
  const now = useNow(running);

  // Follow the running shop unless the user picked one; a new job starts fresh.
  useEffect(() => {
    setPicked(null);
    setStageFilter(null);
    setSelectedTurn(null);
  }, [job.id]);
  const index = picked ?? defaultShopIndex(job);
  const shop = job.shops[Math.min(index, job.shops.length - 1)];

  // Step 6 is running (or done, with step 7 writing the report): the live evaluation panel.
  const evalLive =
    shop.status === "running" &&
    (shop.stages.evaluate.status === "running" || shop.stages.report.status === "running")
      ? (shop.stages.evaluate.progress ?? null)
      : null;
  useDocumentTitle(job);

  const pick = (i: number) => {
    setPicked(i);
    setStageFilter(null);
    setSelectedTurn(null);
  };

  return (
    <>
      <Card
        title={jobTitle(job)}
        subtitle={`Started ${new Date(job.started * 1000).toLocaleTimeString()} · ${formatDuration((job.finished ?? now) - job.started)}`}
      >
        {job.shops.length > 1 && <ShopTabs job={job} selected={job.shops.indexOf(shop)} onSelect={pick} />}
        <ShopHeader shop={shop} />
        <PipelineStages
          stages={shop.stages}
          selected={stageFilter}
          onSelect={(id) => setStageFilter(stageFilter === id ? null : id)}
          now={now}
        />
      </Card>

      <div className="grid gap-6 lg:grid-cols-5">
        <div className="space-y-6 lg:col-span-3">
          <Card title="Conversation" subtitle="The Q&A file's questions, asked one by one in the chat app.">
            {shop.turns.length > 0 ? (
              <TurnGrid
                turns={shop.turns}
                activeTurn={activeTurnIndex(shop.turns)}
                selected={selectedTurn}
                onSelect={(i) => setSelectedTurn(i === selectedTurn ? null : i)}
                running={running}
                pause={shop.status === "running" ? shop.pause : null}
                now={now}
              />
            ) : (
              <p className="text-sm text-slate-500">The questions appear here once step 3 has written the Q&A file.</p>
            )}
          </Card>
          <Card title="Result" subtitle="From the evaluator, compared with the previous run of this shop.">
            {shop.result?.evaluation ? (
              <ResultPanel evaluation={shop.result.evaluation} comparison={shop.result.comparison} />
            ) : evalLive ? (
              <EvalProgressPanel
                progress={evalLive}
                started={shop.stages.evaluate.started}
                now={now}
                evaluatorUrl={evaluatorUrl}
                reporting={shop.stages.report.status === "running"}
              />
            ) : (
              <p className="text-sm text-slate-500">
                {shop.status === "running" || shop.status === "queued"
                  ? "The pass rate appears here after step 6 (Evaluate)."
                  : "No evaluation for this shop in this run."}
              </p>
            )}
            <Files files={shop.files} />
          </Card>
        </div>
        <div className="lg:col-span-2">
          <LogPanel shop={shop} filter={stageFilter} onClear={() => setStageFilter(null)} />
        </div>
      </div>
    </>
  );
}

function jobTitle(job: Job): string {
  const done = job.shops.filter((s) => s.status === "done").length;
  const of = `${done} of ${job.shops.length} shop${job.shops.length > 1 ? "s" : ""} done`;
  switch (job.status) {
    case "running":
      return job.stop_requested ? `Stopping… (${of})` : `Running (${of})`;
    case "done":
      return `Finished: ${of}`;
    case "partial":
      return `Finished with problems: ${of}`;
    case "failed":
      return "Finished: no shop completed";
    case "stopped":
      return `Stopped (${of})`;
  }
}

const SHOP_TONE: Record<ShopRun["status"], string> = {
  queued: "text-slate-500",
  running: "text-brand-700",
  done: "text-emerald-700",
  failed: "text-red-700",
  stopped: "text-amber-800",
  skipped: "text-slate-400",
};

function shopLine(shop: ShopRun): string {
  const stage = currentStage(shop);
  const ev = shop.result?.evaluation;
  switch (shop.status) {
    case "queued":
      return "waiting";
    case "skipped":
      return "not run";
    case "running":
      return stage
        ? `step ${stage.step} of 7 · ${stage.title}${evalPercent(shop) !== null ? ` · ${evalPercent(shop)}%` : ""}`
        : "starting";
    case "done":
      return ev ? `${formatPercent(ev.pass_rate)} pass` : "done";
    case "failed":
      return stage ? `failed at step ${stage.step} · ${stage.title}` : "failed";
    case "stopped":
      return "stopped";
  }
}

function ShopTabs({ job, selected, onSelect }: { job: Job; selected: number; onSelect: (i: number) => void }) {
  return (
    <ol className="mb-4 flex flex-wrap gap-2" aria-label="Shops in this run">
      {job.shops.map((shop, i) => (
        <li key={shop.url}>
          <button
            type="button"
            onClick={() => onSelect(i)}
            aria-pressed={i === selected}
            className={`flex items-center gap-2 rounded-lg px-3 py-2 text-left text-sm ring-1 transition hover:bg-slate-50 ${
              i === selected ? "bg-brand-50 ring-brand-300" : "bg-white ring-slate-200"
            }`}
          >
            <span className="flex size-5 items-center justify-center rounded-full bg-slate-100 text-[11px] font-semibold text-slate-600">
              {i + 1}
            </span>
            <span>
              <span className="block font-medium text-slate-900">{shop.store}</span>
              <span className={`flex items-center gap-1 text-xs ${SHOP_TONE[shop.status]}`}>
                {shop.status === "running" && <Spinner />}
                {shopLine(shop)}
              </span>
            </span>
          </button>
        </li>
      ))}
    </ol>
  );
}

function ShopHeader({ shop }: { shop: ShopRun }) {
  const facts = [
    shop.facts.products !== undefined && `${shop.facts.products} products`,
    shop.facts.qa_turns !== undefined && `${shop.facts.qa_turns} Q&A turns (${shop.facts.qa_source})`,
    shop.run_id && `run ${shop.run_id}`,
  ].filter(Boolean);
  return (
    <div className="mb-3 space-y-2">
      <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
        <a href={shop.url.startsWith("http") ? shop.url : `https://${shop.url}`} target="_blank" rel="noreferrer" className="font-semibold text-slate-900 hover:underline">
          {shop.store}
        </a>
        <span className={SHOP_TONE[shop.status]}>{shopLine(shop)}</span>
        <span className="text-xs text-slate-500">
          {stagesDone(shop)} of 7 steps done{facts.length ? ` · ${facts.join(" · ")}` : ""}
        </span>
      </p>
      {shop.error && <Banner tone="error">{shop.error}</Banner>}
    </div>
  );
}

// --- files and log ------------------------------------------------------------------------

const DATASET_FILES = ["Catalog CSV", "Q&A file", "Raw scrape", "Upload screenshot"];
const RESULT_FILES: [string, string][] = [
  ["evaluation_report.pdf", "Evaluation report (PDF)"],
  ["evaluation.csv", "Evaluation (CSV)"],
  ["evaluation.json", "Evaluation (JSON)"],
  ["summary.md", "Summary"],
  ["conversation.json", "Conversation (JSON)"],
  ["run.log", "Runner log"],
];

function Files({ files }: { files: Record<string, string> }) {
  const dataset = DATASET_FILES.filter((name) => files[name]).map((name) => [name, name] as [string, string]);
  const results = RESULT_FILES.filter(([name]) => files[name]);
  if (dataset.length + results.length === 0) return null;
  const list = (title: string, items: [string, string][]) =>
    items.length > 0 && (
      <div>
        <p className="mb-1.5 text-xs font-medium tracking-wide text-slate-500 uppercase">{title}</p>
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
      </div>
    );
  return (
    <div className="mt-5 grid gap-4 border-t border-slate-100 pt-4 sm:grid-cols-2">
      {list("Test results", results)}
      {list("Dataset", dataset)}
    </div>
  );
}

function LogPanel({ shop, filter, onClear }: { shop: ShopRun; filter: StageId | null; onClear: () => void }) {
  const lines = useMemo(() => (filter ? shop.log.filter((l) => l.stage === filter) : shop.log), [shop.log, filter]);
  const box = useRef<HTMLOListElement>(null);
  const stick = useRef(true);

  useEffect(() => {
    if (box.current && stick.current) box.current.scrollTop = box.current.scrollHeight;
  }, [lines.length, filter]);

  return (
    <Card
      title="Log"
      subtitle={filter ? `Step ${STAGE_BY_ID[filter].step} · ${STAGE_BY_ID[filter].title} only` : "Click a step above to see only its lines."}
      action={
        filter && (
          <button type="button" onClick={onClear} className="rounded-md px-2 py-1 text-xs text-brand-700 hover:bg-brand-50">
            Show all
          </button>
        )
      }
    >
      <ol
        ref={box}
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
        }}
        className="h-[32rem] space-y-0.5 overflow-y-auto rounded-lg bg-slate-950 p-3 font-mono text-[11.5px] leading-relaxed"
      >
        {lines.length === 0 && <li className="text-slate-500">Nothing yet.</li>}
        {lines.map((line, i) => (
          <li key={i} className={`break-words whitespace-pre-wrap ${line.tone === "error" ? "text-red-300" : "text-slate-200"}`}>
            <span className="text-slate-500 tabular-nums">{new Date(line.t * 1000).toLocaleTimeString([], { hour12: false })}</span>{" "}
            {!filter && <span className="text-sky-300">{STAGES.find((s) => s.id === line.stage)?.step ?? "·"} </span>}
            {line.text}
          </li>
        ))}
      </ol>
    </Card>
  );
}

// --- small pieces -------------------------------------------------------------------------

/** The browser tab follows the run ("(62%) Knovia Cart · Test pipeline"). */
function useDocumentTitle(job: Job) {
  const base = useRef(document.title);
  const title = documentTitle(job, base.current);
  useEffect(() => {
    document.title = title;
  }, [title]);
  useEffect(() => {
    const original = base.current;
    return () => {
      document.title = original;
    };
  }, []);
}

/** Unix seconds, updated every second while `ticking`. */
function useNow(ticking: boolean): number {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    setNow(Date.now() / 1000);
    if (!ticking) return;
    const timer = window.setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => window.clearInterval(timer);
  }, [ticking]);
  return now;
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

function Banner({ tone, children }: { tone: "warn" | "error"; children: ReactNode }) {
  return (
    <div
      role={tone === "error" ? "alert" : undefined}
      className={`flex items-start gap-2.5 rounded-xl px-4 py-3 text-sm ${
        tone === "error" ? "bg-red-50 text-red-800" : "bg-amber-50 text-amber-900"
      }`}
    >
      <AlertIcon className="mt-0.5 size-4 shrink-0" />
      <p className="min-w-0 break-words">{children}</p>
    </div>
  );
}

function NumberField(props: { label: string; value: string; hint: string; placeholder?: string; onChange: (v: string) => void }) {
  return (
    <label className="flex items-center justify-between gap-3">
      <span>
        <span className="block text-slate-700">{props.label}</span>
        <span className="block text-xs text-slate-500">{props.hint}</span>
      </span>
      <input
        type="text"
        inputMode="numeric"
        value={props.value}
        placeholder={props.placeholder}
        onChange={(e) => props.onChange(e.target.value.replace(/\D/g, "").slice(0, 4))}
        className="w-20 rounded-lg border border-slate-300 px-2 py-1.5 text-right text-sm tabular-nums shadow-sm focus:border-brand-500 focus:ring-2 focus:ring-brand-200 focus:outline-none disabled:bg-slate-50"
      />
    </label>
  );
}

function Check(props: { checked: boolean; label: string; hint: string; onChange: (v: boolean) => void }) {
  return (
    <label className="flex items-start gap-2">
      <input
        type="checkbox"
        checked={props.checked}
        onChange={(e) => props.onChange(e.target.checked)}
        className="mt-1 size-4 rounded border-slate-300 accent-brand-600"
      />
      <span>
        <span className="block text-slate-700">{props.label}</span>
        <span className="block text-xs text-slate-500">{props.hint}</span>
      </span>
    </label>
  );
}
