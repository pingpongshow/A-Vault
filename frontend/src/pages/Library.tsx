import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, bytes, cap, Item, KIND, readLink } from "../api";
import { attempt, Busy, Dialog, Empty, Field, Page, Problem, toast, TopicSelect, useLoad, useRole } from "../ui";

export default function Library() {
  const [params, setParams] = useSearchParams();
  const get = (k: string) => params.get(k) ?? "";
  const set = (k: string, v: string) => { const p = new URLSearchParams(params); v ? p.set(k, v) : p.delete(k); setParams(p, { replace: true }); };
  const query = new URLSearchParams({ topic: get("topic"), kind: get("kind"), q: get("find"), sort: get("sort") || "new" });
  const { data, error, load } = useLoad<Item[]>("/items?" + query, 15000);
  const [editing, setEditing] = useState<Item>();
  const [picked, setPicked] = useState<Set<number>>();
  const admin = useRole() === "admin";
  const toggle = (id: number) => setPicked((p) => { const n = new Set(p); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const copy = async () => { if (await attempt(() => api("/exports", "POST", { items: [...picked!] }), "Making the USB copy. It will appear under Settings.")) setPicked(undefined); };

  return <Page title="Library" wide actions={admin && (picked ? <><span className="muted">{picked.size} chosen, {bytes(data?.filter((i) => picked.has(i.id)).reduce((n, i) => n + i.size, 0) || 0)}</span><Busy className="primary" disabled={!picked.size} onClick={copy}>Make USB copy</Busy><button onClick={() => setPicked(undefined)}>Cancel</button></> : <><button onClick={() => setPicked(new Set())} disabled={!data?.length}>Make a USB copy</button><Link className="button primary" to="/add">Add content</Link></>)}>
    <div className="filters"><input type="search" aria-label="Filter by title" placeholder="Filter by title" value={get("find")} onChange={(e) => set("find", e.target.value)} />
      <TopicSelect any="All topics" value={get("topic")} onChange={(v) => set("topic", v)} />
      <select aria-label="Type" value={get("kind")} onChange={(e) => set("kind", e.target.value)}><option value="">All types</option>{["pdf", "dataset", "site", "map"].map((k) => <option key={k} value={k}>{KIND[k]}</option>)}</select>
      <select aria-label="Order" value={get("sort") || "new"} onChange={(e) => set("sort", e.target.value)}><option value="new">Newest first</option><option value="title">By title</option><option value="size">Largest first</option></select></div>
    <Problem text={error} />
    {data && !data.length && <Empty title={query.get("topic") || query.get("kind") || query.get("q") ? "Nothing matches these filters" : "The library is empty"} />}
    <ul className="shelf">{data?.map((i) => <li key={i.id} className={picked?.has(i.id) ? "picked" : ""}>
      <div className="cover" data-kind={i.kind}><span>{KIND[i.kind]}</span>{i.kind !== "map" && <img src={`/api/items/${i.id}/image`} alt="" loading="lazy" onError={(e) => e.currentTarget.remove()} />}</div>
      <div className="about"><h2>{picked ? <label><input type="checkbox" checked={picked.has(i.id)} onChange={() => toggle(i.id)} /> {i.title}</label> : <Link to={i.kind === "map" ? "/map" : readLink(i.id)}>{i.title}</Link>}</h2>
        <p className="muted">{KIND[i.kind]}, {cap(i.topic)}, {bytes(i.size)}{i.kind === "pdf" ? `, ${i.pages} pages` : ""}{i.content_date && `, ${i.content_date}`}</p>
        <Status item={i} />
        {admin && !picked && <button className="quiet" onClick={() => setEditing(i)}>Manage<span className="hidden"> {i.title}</span></button>}</div></li>)}</ul>
    {editing && <Manage item={editing} close={(changed) => { setEditing(undefined); if (changed) load(); }} />}
  </Page>;
}

function Status({ item: i }: { item: Item }) {
  if (i.health === "damaged" || i.health === "missing") return <p className="problem">The file is {i.health}. Replace it from the original.</p>;
  if (i.status === "failed") return <p className="problem">{i.error}</p>;
  if (i.status === "indexing") return <p className="notice">Being read. Not every page is searchable yet.</p>;
  if (i.meta.crawl?.last_error) return <p className="notice">The last refresh failed, so this is still the older copy. {i.meta.crawl.last_error}</p>;
  if (i.meta.unread_scans > 0) return <p className="notice">{i.meta.unread_scans} scanned or blank pages have no searchable text.</p>;
  if (i.meta.pdfs > 0 && !i.meta.deep_index) return <p className="notice">{i.meta.pdfs} PDFs inside are not searchable page by page yet. An admin can index them under Manage.</p>;
  return null;
}

function Manage({ item, close }: { item: Item; close: (changed: boolean) => void }) {
  const [title, setTitle] = useState(item.title), [topic, setTopic] = useState(item.topic), [every, setEvery] = useState(String(item.meta.crawl?.every_days ?? 0));
  const [sure, setSure] = useState(false);
  const zim = item.kind === "dataset" || item.kind === "site";
  const save = async () => { if (await attempt(() => api(`/items/${item.id}`, "PATCH", { title, topic, ...(item.meta.crawl ? { every_days: +every } : {}) }), "Saved")) close(true); };
  const start = async (path: string, text: string) => { if (await attempt(() => api(`/items/${item.id}/${path}`, "POST"), text)) close(true); };
  return <Dialog title="Manage item" onClose={() => close(false)}>
    <Field label="Title"><input value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} /></Field>
    <Field label="Topic"><TopicSelect value={topic} onChange={setTopic} /></Field>
    {item.meta.crawl && <Field label="Refresh" hint={`Captured from ${item.meta.crawl.url}`}><select value={every} onChange={(e) => setEvery(e.target.value)}><Often /></select></Field>}
    {(item.source_url || item.license) && <p className="muted break">{item.source_url && <>Source: {item.source_url}<br /></>}{item.license && <>License: {item.license}</>}</p>}
    <div className="actions"><Busy className="primary" onClick={save} disabled={!title.trim()}>Save</Busy>
      {item.meta.crawl && <Busy onClick={() => start("recrawl", "Refreshing. The current copy stays until the new one is ready.")}>Refresh now</Busy>}
      {item.kind === "pdf" && <Busy onClick={() => start("reindex", "Reading it again")}>Read again</Busy>}
      {zim && <Busy onClick={() => start("reindex", "Indexing the PDFs inside")}>{item.has_index ? "Index PDFs inside" : "Index again"}</Busy>}
      {zim && item.meta.unread_scans > 0 && <Busy onClick={() => start("reindex?ocr=true", "Reading scanned pages. This can take hours.")}>Read scanned pages</Busy>}</div>
    <hr />
    {sure ? <div><p>Delete “{item.title}” and free {bytes(item.size)}? This can't be undone.</p><div className="actions"><Busy className="danger" onClick={async () => { if (await attempt(() => api(`/items/${item.id}`, "DELETE"))) { toast("Deleted"); close(true); } }}>Delete</Busy><button onClick={() => setSure(false)}>Keep it</button></div></div>
      : <button className="quiet danger-text" onClick={() => setSure(true)}>Delete from the library</button>}
  </Dialog>;
}

export const Often = () => <><option value="0">Only when asked</option><option value="7">Every week</option><option value="30">Every month</option><option value="90">Every 3 months</option><option value="365">Every year</option></>;
