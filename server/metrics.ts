/** Counters for /api/metrics, in the Prometheus text exposition format (version 0.0.4). */

const requests = new Map<string, { method: string; route: string; status: string; count: number; seconds: number }>();

/** Count one finished request. `route` is the route pattern (/api/runs/:id), never the raw URL, so labels stay few. */
export function countRequest(method: string, route: string, status: number, milliseconds: number) {
  const key = `${method} ${route} ${status}`;
  const row = requests.get(key) ?? { method, route, status: String(status), count: 0, seconds: 0 };
  row.count += 1;
  row.seconds += milliseconds / 1000;
  requests.set(key, row);
}

export function resetRequests() {
  requests.clear();
}

export interface Sample {
  redis: boolean;
  workerOnline: boolean;
  queue: Record<string, number>; // BullMQ counts: waiting, active, delayed, paused, prioritized ...
  lab: { running: number; waiting: number; limit: number };
  papers: number;
  accounts: { users: number; sessions: number };
  uptimeSeconds: number;
}

const escape = (value: string) => value.replace(/\\/g, "\\\\").replace(/\n/g, "\\n").replace(/"/g, '\\"');
const labels = (pairs: Record<string, string>) =>
  `{${Object.entries(pairs).map(([k, v]) => `${k}="${escape(v)}"`).join(",")}}`;

export function render(sample: Sample): string {
  const out: string[] = [];
  const metric = (name: string, type: "gauge" | "counter", help: string, rows: [Record<string, string> | null, number][]) => {
    out.push(`# HELP ${name} ${help}`, `# TYPE ${name} ${type}`);
    for (const [pairs, value] of rows) out.push(`${name}${pairs ? labels(pairs) : ""} ${Number.isFinite(value) ? value : 0}`);
  };
  metric("prove_up", "gauge", "1 while this API process answers.", [[null, 1]]);
  metric("prove_redis_up", "gauge", "Whether Redis answers.", [[null, sample.redis ? 1 : 0]]);
  metric("prove_worker_up", "gauge", "Whether a paper worker's heartbeat is fresh.", [[null, sample.workerOnline ? 1 : 0]]);
  metric("prove_queue_jobs", "gauge", "Paper-writing jobs in the queue, by state.",
    Object.entries(sample.queue).map(([state, n]) => [{ state }, n]));
  metric("prove_lab_jobs", "gauge", "Lab, revise and move jobs on this server, by state.",
    [[{ state: "running" }, sample.lab.running], [{ state: "waiting" }, sample.lab.waiting]]);
  metric("prove_lab_slots", "gauge", "Lab jobs allowed at once (PROVE_JOBS).", [[null, sample.lab.limit]]);
  metric("prove_papers", "gauge", "Paper folders on this server.", [[null, sample.papers]]);
  metric("prove_users", "gauge", "Accounts.", [[null, sample.accounts.users]]);
  metric("prove_sessions_active", "gauge", "Sign-in sessions that have not expired.", [[null, sample.accounts.sessions]]);
  metric("prove_process_uptime_seconds", "gauge", "Seconds since this API process started.", [[null, Math.round(sample.uptimeSeconds)]]);
  const rows = [...requests.values()].sort((a, b) => `${a.route}${a.method}${a.status}`.localeCompare(`${b.route}${b.method}${b.status}`));
  metric("prove_http_requests_total", "counter", "HTTP requests answered, by route pattern, method and status.",
    rows.map((r) => [{ method: r.method, route: r.route, status: r.status }, r.count]));
  metric("prove_http_request_duration_seconds_sum", "counter", "Total seconds spent answering, by route pattern, method and status.",
    rows.map((r) => [{ method: r.method, route: r.route, status: r.status }, Number(r.seconds.toFixed(6))]));
  return `${out.join("\n")}\n`;
}
