import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, binder, bytes, Item, KIND } from "../api";
import { attempt, Dialog, Empty, Field, Problem, toast, useLoad, useMe, useRole } from "../ui";
import { CardForm } from "./Emergency";

export default function Reader() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const path = params.get("path") ?? "", page = +(params.get("page") ?? 0), q = params.get("q") ?? "";
  const { data: item, error } = useLoad<Item>(`/items/${id}`);
  const { me } = useMe();
  const role = useRole(), go = useNavigate();
  const frame = useRef<HTMLIFrameElement>(null);
  const [src, setSrc] = useState(""), [problem, setProblem] = useState("");
  const [here, setHere] = useState({ path, page, title: "" });
  const [open, setOpen] = useState<"note" | "card" | "binder">();
  const pdf = item?.kind === "pdf" || page > 0;

  useEffect(() => {
    setHere({ path, page, title: "" });
    if (!item || String(item.id) !== id) return;
    document.title = `${item.title} · A-Vault`;
    if (pdf) {
      const file = `/api/items/${item.id}/file${path ? "?path=" + encodeURIComponent(path) : ""}`;
      const words = q.replace(/["“”]/g, "").replace(/(^|\s)-\S+/g, " ").trim();
      setSrc(`/pdfjs/web/viewer.html?file=${encodeURIComponent(file)}#page=${page || 1}${words ? `&search=${encodeURIComponent(words)}` : ""}`);
      return;
    }
    if (item.kind !== "dataset" && item.kind !== "site") return;
    const origin = me.content_origin || `${location.protocol}//${location.hostname}:${me.content_port}`;
    api<{ path: string }>(`/items/${item.id}/open?path=${encodeURIComponent(path)}`).then((r) => { setSrc(origin + r.path); setProblem(""); }, (e) => setProblem(e.message));
  }, [item, id, path, page, q, pdf, me]);

  // Follow along as the reader moves, so bookmarks point at the page on screen.
  useEffect(() => {
    if (pdf) {
      const timer = setInterval(() => {
        const n = (frame.current?.contentWindow as any)?.PDFViewerApplication?.page;
        if (n) setHere((h) => (h.page === n ? h : { path, page: n, title: "" }));
      }, 700);
      return () => clearInterval(timer);
    }
    const f = (e: MessageEvent) => {
      if (e.source !== frame.current?.contentWindow || typeof e.data?.avault !== "string" || !item?.book) return;
      const start = `/content/${item.book}/`;
      let now = e.data.avault;
      try { now = decodeURIComponent(now); } catch { /* keep as is */ }
      if (now.startsWith(start)) setHere({ path: now.slice(start.length), page: 0, title: String(e.data.title ?? "").slice(0, 200) });
    };
    addEventListener("message", f);
    return () => removeEventListener("message", f);
  }, [pdf, item, path]);

  if (error) return <main className="page"><Problem text={error} /><Link to="/library">Back to the library</Link></main>;
  if (!item) return <main className="page" />;
  if (["map", "note", "card"].includes(item.kind)) return <main className="page"><Empty title={item.title}><p>This opens elsewhere in the app.</p></Empty></main>;
  const name = here.title || item.title;
  const mark = () => attempt(() => api("/bookmarks", "POST", { item_id: item.id, path: here.path, page: here.page, title: here.page ? `${name}, page ${here.page}` : name }), "Bookmarked");
  return <main className="reader">
    <header><button className="quiet" onClick={() => (history.length > 1 ? go(-1) : go("/library"))}>Back</button>
      <div className="reader-title"><h1>{item.title}</h1><p className="muted">{[KIND[item.kind], item.source !== item.title && item.source, item.content_date, bytes(item.size)].filter(Boolean).join(", ")}</p></div>
      <div className="actions">{role !== "guest" && <><button onClick={mark}>Bookmark</button><button onClick={() => setOpen("note")}>Note</button></>}
        <button onClick={() => { if (here.page) setOpen("binder"); else if (!here.path) toast("Open a page first, then add it.", true); else { binder.add({ item_id: item.id, path: here.path, page: 0, to: 0, title: name }); toast("Added to the binder"); } }}>Add to binder</button>
        {role === "admin" && <button onClick={() => setOpen("card")}>Make quick card</button>}</div></header>
    <Problem text={problem} />
    {src && <iframe ref={frame} key={item.id + path} src={src} title={item.title} allow="fullscreen" />}
    {open === "note" && <NoteAbout item={item} here={here} name={name} close={() => setOpen(undefined)} />}
    {open === "binder" && <PageRange item={item} here={here} close={() => setOpen(undefined)} />}
    {open === "card" && <Dialog title="Make a quick card" onClose={() => setOpen(undefined)}><CardForm start={{ title: "", topic: item.topic, steps: [], source: here.page ? `${item.title}, page ${here.page}` : name, source_url: item.source_url, content_date: item.content_date, from_item: item.id, from_path: here.path, from_page: here.page }} done={() => { setOpen(undefined); toast("Card added to Emergency"); }} /></Dialog>}
  </main>;
}

type Here = { path: string; page: number };
function NoteAbout({ item, here, name, close }: { item: Item; here: Here; name: string; close: () => void }) {
  const [title, setTitle] = useState(here.page ? `${name}, page ${here.page}` : name), [body, setBody] = useState("");
  return <Dialog title="Note about this page" onClose={close}><form onSubmit={async (e) => { e.preventDefault(); if (await attempt(() => api("/notes", "POST", { title, body, topic: item.topic, about_item: item.id, about_path: here.path, about_page: here.page }), "Note saved")) close(); }}>
    <Field label="Title"><input required maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
    <Field label="Note"><textarea autoFocus rows={7} value={body} onChange={(e) => setBody(e.target.value)} /></Field><button className="primary">Save note</button></form></Dialog>;
}
function PageRange({ item, here, close }: { item: Item; here: Here; close: () => void }) {
  const [from, setFrom] = useState(here.page), [to, setTo] = useState(here.page);
  return <Dialog title="Add pages to the binder" onClose={close}><form onSubmit={(e) => { e.preventDefault(); binder.add({ item_id: item.id, path: here.path, page: from, to: Math.max(from, to), title: item.title }); toast("Added to the binder"); close(); }}>
    <div className="row"><Field label="From page"><input type="number" min={1} max={item.kind === "pdf" ? item.pages : undefined} value={from} onChange={(e) => setFrom(+e.target.value)} /></Field><Field label="To page"><input type="number" min={from} max={item.kind === "pdf" ? item.pages : undefined} value={to} onChange={(e) => setTo(+e.target.value)} /></Field></div><button className="primary">Add pages</button></form></Dialog>;
}
