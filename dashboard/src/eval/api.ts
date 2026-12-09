import { useCallback, useEffect, useRef, useState } from "react";
import type { HistoryRow, Job, JobOptions, Status } from "./types";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: init?.body ? { "Content-Type": "application/json" } : undefined,
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(body?.error ?? `${response.status} ${response.statusText}`);
  return body as T;
}

/** Link to a file under data/ (served by the server). */
export function fileUrl(path: string, view = false): string {
  return `/files/${path.split("/").map(encodeURIComponent).join("/")}${view ? "?view=1" : ""}`;
}

/**
 * The server's state: the current job (polled every second while it runs), the service
 * status and the run history. `error` is set when the server can't be reached.
 */
export function usePipeline() {
  const [job, setJob] = useState<Job | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [history, setHistory] = useState<HistoryRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const running = job?.status === "running";
  const wasRunning = useRef(false);

  const refreshStatus = useCallback(() => {
    call<Status>("/api/status").then(setStatus, () => setStatus(null));
  }, []);
  const refreshHistory = useCallback(() => {
    call<HistoryRow[]>("/api/runs").then(setHistory, () => undefined);
  }, []);

  // The job: once a second while it runs, every 10 s otherwise (another tab may start one).
  useEffect(() => {
    let cancelled = false;
    const load = () =>
      call<Job | null>("/api/jobs/current").then(
        (next) => {
          if (cancelled) return;
          setJob(next);
          setError(null);
        },
        () => !cancelled && setError("The server is not reachable. Start it with: python -m server"),
      );
    load();
    const timer = window.setInterval(load, running ? 1000 : 10_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [running]);

  // Status and history: on load, every 15 s, and when a job finishes.
  useEffect(() => {
    refreshStatus();
    refreshHistory();
    const timer = window.setInterval(refreshStatus, 15_000);
    return () => window.clearInterval(timer);
  }, [refreshStatus, refreshHistory]);
  useEffect(() => {
    if (wasRunning.current && !running) {
      refreshHistory();
      refreshStatus();
    }
    wasRunning.current = running;
  }, [running, refreshHistory, refreshStatus]);

  const start = useCallback(async (urls: string[], options: JobOptions) => {
    const next = await call<Job>("/api/jobs", { method: "POST", body: JSON.stringify({ urls, ...options }) });
    setJob(next);
    return next;
  }, []);

  const stop = useCallback(async () => {
    setJob(await call<Job>("/api/jobs/current/stop", { method: "POST" }));
  }, []);

  /** Deletes one run folder on the server, then reloads the history. Throws the server's reason. */
  const deleteRun = useCallback(
    async (dataset: string, runId: string) => {
      await call<{ deleted: string }>(`/api/runs/${encodeURIComponent(dataset)}/${encodeURIComponent(runId)}`, {
        method: "DELETE",
      });
      refreshHistory();
    },
    [refreshHistory],
  );

  return { job, status, history, error, start, stop, deleteRun, refreshStatus };
}
