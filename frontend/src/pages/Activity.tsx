import { api, Job } from "../api";
import { attempt, Bar, Page, Problem, useLoad } from "../ui";

const STATE: Record<string, string> = { queued: "Waiting", running: "Running", paused: "Paused", done: "Done", failed: "Failed", cancelled: "Cancelled" };
export default function Activity() {
  const { data, error, load } = useLoad<{ jobs: Job[]; worker: boolean }>("/jobs", 1500);
  const act = (j: Job, action: string) => attempt(() => api(`/jobs/${j.id}/${action}`, "POST")).then(load);
  return <Page title="Activity" lead="Downloads, captures and files being read."><Problem text={error} />
    {data && !data.worker && <p className="problem">The background worker is not running, so nothing here will move. Start it with: docker compose up -d worker</p>}
    {data && !data.jobs.length && <p className="muted">Nothing has run yet.</p>}
    <JobList jobs={data?.jobs ?? []} act={act} /></Page>;
}
export function JobList({ jobs, act }: { jobs: Job[]; act: (j: Job, action: string) => void }) {
  return <ul className="jobs">{jobs.map((j) => { const live = ["running", "queued", "paused"].includes(j.state), ends = !live; return <li key={j.id} data-state={j.state}><div><b>{j.title}</b><p className={j.error ? "bad" : "muted"}>{STATE[j.state]}{j.want === "pause" ? ", pausing" : j.want ? ", stopping" : ""}{(j.error || j.detail) && j.state !== "paused" && `. ${j.error || j.detail}`}</p>{live && <Bar part={j.progress} />}</div>
    <div className="actions">{(j.state === "queued" || (j.state === "running" && !["crawl", "ingest", "map", "backup", "export", "scrub"].includes(j.kind))) && !j.want && <button className="quiet" onClick={() => act(j, "pause")}>Pause</button>}{j.state === "paused" && <button onClick={() => act(j, "resume")}>Resume</button>}{j.state === "failed" && <button onClick={() => act(j, "retry")}>Retry</button>}{live && !j.want && <button className="quiet" onClick={() => act(j, "cancel")}>Cancel</button>}{ends && <button className="quiet" onClick={() => act(j, "clear")}>Clear<span className="hidden"> {j.title}</span></button>}</div></li>; })}</ul>;
}
