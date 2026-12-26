import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api, cap, Me } from "./api";

export const MeContext = createContext<{ me: Me; reload: () => void }>(null as any);
export const useMe = () => useContext(MeContext);
export const useRole = () => useMe().me.user?.role ?? "guest";

/** Loads a path, keeps the last good data on refresh, and optionally polls. */
export function useLoad<T = any>(path: string | null, every = 0) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const latest = useRef(path);
  latest.current = path;
  const load = useCallback(async () => {
    if (!path) return;
    try {
      const got = await api<T>(path);
      if (latest.current === path) { setData(got); setError(""); }
    } catch (e: any) { if (latest.current === path) setError(e.message); }
  }, [path]);
  useEffect(() => {
    load();
    if (!every) return;
    const timer = setInterval(() => document.visibilityState === "visible" && load(), every);
    return () => clearInterval(timer);
  }, [load, every]);
  return { data, error, load, setData };
}

let say: (text: string, bad?: boolean) => void = () => {};
export const toast = (text: string, bad = false) => say(text, bad);
export function Toasts() {
  const [note, setNote] = useState<{ text: string; bad: boolean; n: number }>();
  useEffect(() => { say = (text, bad = false) => setNote({ text, bad, n: Date.now() }); }, []);
  useEffect(() => { if (note) { const t = setTimeout(() => setNote(undefined), note.bad ? 8000 : 4000); return () => clearTimeout(t); } }, [note]);
  return <div className="toasts" role="status">{note && <div key={note.n} className={note.bad ? "toast bad" : "toast"}>{note.text}</div>}</div>;
}

/** Runs an action, reports failure, and says whether it worked. */
export async function attempt(work: () => Promise<unknown>, done = ""): Promise<boolean> {
  try { await work(); if (done) toast(done); return true; } catch (e: any) { toast(e.message, true); return false; }
}

export function Busy({ onClick, children, className = "", disabled = false }: { onClick: () => Promise<unknown>; children: ReactNode; className?: string; disabled?: boolean }) {
  const [busy, setBusy] = useState(false);
  return <button type="button" className={className} disabled={busy || disabled} aria-busy={busy}
    onClick={async () => { setBusy(true); try { await onClick(); } finally { setBusy(false); } }}>{children}</button>;
}

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { const d = ref.current; if (d && !d.open) d.showModal(); }, []);
  return <dialog ref={ref} aria-label={title} onClose={onClose} onMouseDown={(e) => e.target === ref.current && ref.current?.close()}>
    <div className="dialog-in"><header><h2>{title}</h2><button type="button" className="quiet" onClick={() => ref.current?.close()}>Close</button></header>{children}</div>
  </dialog>;
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}{hint && <small>{hint}</small>}</label>;
}

export function TopicSelect({ value, onChange, any = "" }: { value: string; onChange: (v: string) => void; any?: string }) {
  const { me } = useMe();
  return <select value={value} onChange={(e) => onChange(e.target.value)} aria-label="Topic">
    {any && <option value="">{any}</option>}{me.topics.map((t) => <option key={t} value={t}>{cap(t)}</option>)}
  </select>;
}

export const Problem = ({ text }: { text: string }) => (text ? <p className="problem" role="alert">{text}</p> : null);
export const Bar = ({ part }: { part: number }) => <div className="bar" role="progressbar" aria-valuenow={Math.round(part * 100)} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${part * 100}%` }} /></div>;
export const Page = ({ title, lead, actions, children, wide = false }: { title: string; lead?: ReactNode; actions?: ReactNode; children: ReactNode; wide?: boolean }) => {
  useEffect(() => { document.title = `${title} · A-Vault`; }, [title]);
  return <main className={wide ? "page wide" : "page"}><div className="page-head"><div><h1>{title}</h1>{lead && <p className="lead">{lead}</p>}</div>{actions && <div className="actions">{actions}</div>}</div>{children}</main>;
};
export const Empty = ({ title, children }: { title: string; children?: ReactNode }) => <div className="empty"><h2>{title}</h2>{children}</div>;
