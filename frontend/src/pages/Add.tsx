import { FormEvent, useEffect, useRef, useState } from "react";
import { NavLink, useParams } from "react-router-dom";
import { api, bytes, cap, Entry, Job, upload, when } from "../api";
import { attempt, Bar, Busy, Field, Page, Problem, toast, TopicSelect, useLoad } from "../ui";
import { JobList } from "./Activity";
import { Often } from "./Library";

const SHOWN: Record<string, string[]> = { files: ["ingest", "pdf", "index"], websites: ["crawl"], datasets: ["download", "index"] };
export default function Add() {
  const { tab = "files" } = useParams();
  const jobs = useLoad<{ jobs: Job[] }>("/jobs", 2000);
  const mine = (jobs.data?.jobs ?? []).filter((j) => (SHOWN[tab] ?? []).includes(j.kind) && ["running", "queued", "paused", "failed"].includes(j.state));
  return <Page title="Add content"><div className="tabs"><NavLink to="/add" end>Files</NavLink><NavLink to="/add/websites">Websites</NavLink><NavLink to="/add/datasets">Datasets</NavLink></div>
    {mine.length > 0 && <section><h2>In progress</h2><JobList jobs={mine} act={(j, a) => attempt(() => api(`/jobs/${j.id}/${a}`, "POST")).then(jobs.load)} /></section>}
    {tab === "websites" ? <Websites started={jobs.load} /> : tab === "datasets" ? <Datasets started={jobs.load} busy={mine.length} /> : <Files started={jobs.load} />}</Page>;
}

function Files({ started }: { started: () => void }) {
  const [topic, setTopic] = useState(""), [list, setList] = useState<{ name: string; part: number; error?: string; done?: boolean }[]>([]), [over, setOver] = useState(false), [link, setLink] = useState("");
  const pick = useRef<HTMLInputElement>(null);
  const send = async (files: File[]) => {
    const base = list.length;
    setList((l) => [...l, ...files.map((f) => ({ name: f.name, part: 0 }))]);
    const set = (i: number, v: object) => setList((l) => l.map((x, n) => (n === base + i ? { ...x, ...v } : x)));
    for (const [i, f] of files.entries()) { try { await upload(f, topic, (part) => set(i, { part })); set(i, { part: 1, done: true }); } catch (e: any) { set(i, { error: e.message }); } started(); }
  };
  return <>
    <section><p>Add PDFs, ZIM datasets or PMTiles maps. Scanned PDFs are read automatically so they can be searched.</p>
      <Field label="Topic"><TopicSelect any="Choose for me" value={topic} onChange={setTopic} /></Field>
      <div className={over ? "drop over" : "drop"} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); send([...e.dataTransfer.files]); }}>
        <p>Drop files here</p><button className="primary" onClick={() => pick.current?.click()}>Choose files</button><input ref={pick} type="file" multiple hidden accept=".pdf,.zim,.pmtiles" onChange={(e) => { send([...(e.target.files ?? [])]); e.target.value = ""; }} /></div>
      {list.length > 0 && <ul className="jobs">{list.map((f, i) => <li key={i}><div><b>{f.name}</b><p className={f.error ? "bad" : "muted"}>{f.error ?? (f.done ? "Uploaded" : `${Math.round(f.part * 100)}%`)}</p>{!f.done && !f.error && <Bar part={f.part} />}</div></li>)}</ul>}</section>
    <section><h2>From a link</h2><form className="row end" onSubmit={async (e) => { e.preventDefault(); if (await attempt(() => api("/downloads", "POST", { url: link, topic: topic || "reference" }), "Download started")) { setLink(""); started(); } }}><Field label="Address of a PDF, ZIM or PMTiles file"><input type="url" required value={link} onChange={(e) => setLink(e.target.value)} placeholder="https://" /></Field><button>Download</button></form></section>
    <section><h2>From a drive</h2><p>For very large files or a whole folder, copy them into <code>import</code> inside the data folder on the server. They are moved into the library within a minute. A folder named after a topic, such as <code>import/medical</code>, sets the topic.</p></section></>;
}

function Websites({ started }: { started: () => void }) {
  const [v, setV] = useState({ url: "", title: "", topic: "reference", scope: "prefix", max_pages: 500, max_mb: 1000, max_minutes: 240, every_days: 0 });
  const set = (k: string) => (e: any) => setV({ ...v, [k]: ["max_pages", "max_mb", "max_minutes", "every_days"].includes(k) ? +e.target.value : e.target.value });
  const submit = async (e: FormEvent) => { e.preventDefault(); if (await attempt(() => api("/crawls", "POST", v), "Capture started")) { setV({ ...v, url: "", title: "" }); started(); } };
  return <section><p>Saves a working copy of a site, with its pictures and layout. Some sites block this or need a login.</p><form onSubmit={submit}>
    <Field label="Web address"><input type="url" required autoFocus value={v.url} onChange={set("url")} placeholder="https://example.com/guides/" /></Field>
    <Field label="How much to save"><select value={v.scope} onChange={set("scope")}><option value="page">This page only</option><option value="prefix">This page and everything under its address</option><option value="host">The whole site</option><option value="domain">The whole site and its subdomains</option></select></Field>
    <div className="row"><Field label="Title"><input maxLength={200} value={v.title} onChange={set("title")} placeholder="Uses the site's address" /></Field><Field label="Topic"><TopicSelect value={v.topic} onChange={(topic) => setV({ ...v, topic })} /></Field></div>
    <div className="row"><Field label="Stop after pages"><input type="number" min={1} max={100000} value={v.max_pages} onChange={set("max_pages")} /></Field><Field label="Stop after MB"><input type="number" min={10} max={200000} value={v.max_mb} onChange={set("max_mb")} /></Field><Field label="Stop after minutes"><input type="number" min={1} max={10080} value={v.max_minutes} onChange={set("max_minutes")} /></Field></div>
    <Field label="Refresh" hint="The old copy stays until a new one is complete."><select value={v.every_days} onChange={set("every_days")}><Often /></select></Field>
    <p className="muted">Keep captures for personal use, and check that the site allows it.</p><button className="primary">Capture site</button></form></section>;
}

function Datasets({ started, busy }: { started: () => void; busy: number }) {
  const [q, setQ] = useState(""), [typed, setTyped] = useState(""), [topic, setTopic] = useState(""), [state, setState] = useState("");
  const { data, error, load } = useLoad(`/catalog?q=${encodeURIComponent(q)}&topic=${topic}&state=${state}`, busy ? 4000 : 0);
  const asked = useRef(false);
  useEffect(() => { const t = setTimeout(() => setQ(typed), 250); return () => clearTimeout(t); }, [typed]);
  useEffect(() => { load(); }, [busy, load]);
  const refresh = (quiet = false) => attempt(async () => { const r = await api("/catalog/refresh", "POST"); if (!quiet) toast(`${r.total} datasets listed`); await load(); });
  useEffect(() => { if (data && !data.fetched && !asked.current) { asked.current = true; refresh(true); } }, [data]); // eslint-disable-line
  const install = (keys: string[], text: string) => attempt(() => api("/catalog/install", "POST", { keys }), text).then(() => { load(); started(); });
  const room = data ? data.free - data.reserve : 0;
  return <><section><p>Ready-made collections from the free Kiwix library. Nothing downloads until you choose it. {data && <b>{bytes(Math.max(0, room))} available.</b>}</p><Problem text={error} />
    {data?.fetched > 0 && <><h2>Starter packs</h2><ul className="packs">{data.packs.map((p: any) => <li key={p.id}><h3>{p.title}</h3><p className="size">{bytes(p.size)}</p><p>{p.summary}</p>{p.missing.length > 0 && <p className="muted">{p.missing.length} of its datasets are not in the current catalog.</p>}
      <details><summary>{p.entries.length} datasets</summary><ul>{p.entries.map((e: Entry) => <li key={e.key}>{e.title} <span className="muted">{e.state === "installed" ? "Installed" : bytes(e.size)}</span></li>)}</ul></details>
      {!p.entries.some((e: Entry) => e.state === "available") ? <p className="muted">{p.entries.some((e: Entry) => e.state === "downloading") ? "Downloading" : "Installed"}</p> : p.left > room ? <p className="notice">Needs {bytes(p.left - room)} more space.</p> : <Busy onClick={() => install(p.entries.filter((e: Entry) => e.state === "available").map((e: Entry) => e.key), `${p.title} pack is downloading`)}>Install {bytes(p.left)}</Busy>}</li>)}</ul></>}</section>
    <section><div className="page-head"><h2>All datasets</h2><div className="actions"><span className="muted">{data && `List updated ${when(data.fetched).replace("Never", "never")}`}</span><Busy onClick={() => refresh()}>Update list</Busy></div></div>
      <div className="filters"><input type="search" aria-label="Find a dataset" placeholder="Find a dataset" value={typed} onChange={(e) => setTyped(e.target.value)} /><TopicSelect any="All topics" value={topic} onChange={setTopic} /><select aria-label="Status" value={state} onChange={(e) => setState(e.target.value)}><option value="">Any status</option><option value="installed">Installed</option><option value="update">Update available</option></select></div>
      {data && data.fetched > 0 && <p className="muted">{data.matches} datasets{data.matches > 150 && ", first 150 shown"}</p>}
      <ul className="catalog">{data?.entries.map((e: Entry) => <li key={e.key + e.date}><div><b>{e.title}</b>{e.flavour && <span className="muted"> {({ maxi: "with pictures", nopic: "without pictures", mini: "introductions only" } as any)[e.flavour] ?? e.flavour}</span>}<p>{e.summary}</p><p className="muted">{cap(e.topic)}, {bytes(e.size)}, {e.date}{!e.indexed && ", will be indexed after download"}</p></div>
        {e.state === "installed" ? <span className="muted">Installed</span> : e.state === "downloading" ? <span className="muted">Downloading</span> : e.size > room ? <span className="muted">Too large for this disk</span> : <Busy onClick={() => install([e.key], `${e.title} is downloading`)}>{e.state === "update" ? "Update" : "Download"}<span className="hidden"> {e.title}</span></Busy>}</li>)}</ul></section></>;
}
