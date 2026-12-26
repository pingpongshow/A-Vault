import { FormEvent, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, cap, Hit, Item, KIND, readLink } from "../api";
import { Problem, TopicSelect, useLoad, useMe, useRole } from "../ui";

export const hitLink = (h: Hit, q: string) => (h.kind === "note" ? `/notes#note-${h.item_id}` : h.kind === "card" ? `/emergency#card-${h.item_id}` : readLink(h.item_id, h.path, h.page, q));

export default function Home() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "", topic = params.get("topic") ?? "", kind = params.get("kind") ?? "";
  const [draft, setDraft] = useState(q);
  const [found, setFound] = useState<{ results: Hit[]; ms: number; incomplete: string[]; q: string }>();
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const box = useRef<HTMLInputElement>(null);
  const { me } = useMe();
  const role = useRole();
  const { data: overview } = useLoad("/overview");
  const { data: recent } = useLoad<Item[]>("/items");

  useEffect(() => { setDraft(q); document.title = q ? `${q} · A-Vault` : "A-Vault"; }, [q]);
  useEffect(() => {
    if (!q) { setFound(undefined); setError(""); return; }
    let live = true;
    setBusy(true);
    const p = new URLSearchParams({ q, limit: "50" });
    if (topic) p.set("topic", topic);
    if (kind) p.set("kind", kind);
    api("/search?" + p).then((r) => { if (live) { setFound({ ...r, q }); setError(""); } }, (e) => live && setError(e.message)).finally(() => live && setBusy(false));
    return () => { live = false; };
  }, [q, topic, kind]);
  useEffect(() => {
    const f = (e: KeyboardEvent) => { if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test((e.target as HTMLElement).tagName)) { e.preventDefault(); box.current?.focus(); } };
    addEventListener("keydown", f); return () => removeEventListener("keydown", f);
  }, []);
  const change = (next: Record<string, string>) => { const p = new URLSearchParams(params); for (const [k, v] of Object.entries(next)) v ? p.set(k, v) : p.delete(k); setParams(p); };
  const submit = (e: FormEvent) => { e.preventDefault(); change({ q: draft.trim() }); };
  const empty = recent && !recent.length;

  return <main className={q ? "page search has-query" : "page search"}>
    <form role="search" onSubmit={submit} className="searchbox">
      {!q && <h1>{me.name}</h1>}
      <div className="search-row"><input ref={box} type="search" aria-label="Search the library" placeholder="Search every page in the library" value={draft} onChange={(e) => setDraft(e.target.value)} autoFocus={!q} /><button className="primary">Search</button></div>
      {!q && <p className="hint">Use “quotes” for an exact phrase and -word to leave something out.</p>}
    </form>
    {q ? <section aria-label="Results">
      <div className="filters"><TopicSelect any="All topics" value={topic} onChange={(v) => change({ topic: v })} />
        <select aria-label="Type" value={kind} onChange={(e) => change({ kind: e.target.value })}><option value="">All types</option>{Object.entries(KIND).filter(([k]) => k !== "map").map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
        <span className="muted" role="status">{busy ? "Searching" : found ? `${found.results.length}${found.results.length === 50 ? "+" : ""} results in ${(found.ms / 1000).toFixed(2)} s` : ""}</span></div>
      <Problem text={error} />
      {found && found.incomplete.length > 0 && <p className="notice">No answer in time from {found.incomplete.join(", ")}. Search again to include {found.incomplete.length > 1 ? "them" : "it"}.</p>}
      <ol className={busy ? "hits stale" : "hits"}>{found?.results.map((h, i) => <li key={i}>
        <Link to={hitLink(h, found.q)}><h2>{h.title}</h2></Link>
        <p className="from"><span className="kind">{KIND[h.kind]}</span>{h.page > 0 && <span>Page {h.page}</span>}{h.item_title !== h.title && <span>{h.item_title}</span>}{h.source && h.source !== h.item_title && <span>{h.source}</span>}{h.date && <span>{h.date}</span>}</p>
        <p>{h.snippet.map(([t, hit], n) => (hit ? <mark key={n}>{t}</mark> : t))}</p></li>)}</ol>
      {found && !busy && !found.results.length && <div className="empty"><h2>Nothing matches “{found.q}”</h2><p>Try fewer or different words{topic || kind ? ", or clear the filters" : ""}.</p></div>}
    </section> : <>
      {overview && Object.keys(overview.topics).length > 0 && <section><h2>Topics</h2><ul className="topics">{me.topics.filter((t) => overview.topics[t]).map((t) => <li key={t}><Link to={`/library?topic=${t}`}>{cap(t)}<span>{overview.topics[t]}</span></Link></li>)}</ul></section>}
      {empty ? <div className="empty"><h2>The library is empty</h2>{role === "admin" ? <><p>Add your own PDFs, capture a website, or choose from hundreds of ready-made datasets.</p><p className="actions"><Link className="button primary" to="/add">Add files</Link><Link className="button" to="/add/datasets">Browse datasets</Link></p></> : <p>An admin needs to add something first.</p>}</div>
        : recent && <section><h2>Recently added</h2><ul className="plain">{recent.slice(0, 8).map((i) => <li key={i.id}><Link to={i.kind === "map" ? "/map" : readLink(i.id)}>{i.title}</Link><span className="muted">{KIND[i.kind]}, {cap(i.topic)}</span></li>)}</ul></section>}
    </>}
  </main>;
}
