import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, binder, cap, Item, readLink } from "../api";
import { attempt, Busy, Dialog, Field, Problem, toast, TopicSelect, useLoad, useRole } from "../ui";

export default function Emergency() {
  const { data, error, load } = useLoad<Item[]>("/cards");
  const [open, setOpen] = useState<number>();
  const [editing, setEditing] = useState<Item | "new">();
  const admin = useRole() === "admin";
  useEffect(() => { document.title = "Emergency · A-Vault"; const id = +location.hash.replace("#card-", ""); if (id) setOpen(id); }, []);
  useEffect(() => { if (data && open) document.getElementById(`card-${open}`)?.scrollIntoView({ block: "start" }); }, [data]); // eslint-disable-line
  return <main className="emergency">
    <header><h1>Emergency</h1><p>If you can reach emergency services, call them first.</p></header>
    <Problem text={error} />
    <ul className="cards">{data?.map((c) => { const steps: string[] = c.meta.steps ?? [], on = open === c.id; return <li key={c.id} id={`card-${c.id}`} className={on ? "on" : ""}>
      <button className="card-head" aria-expanded={on} onClick={() => setOpen(on ? undefined : c.id)}><span>{c.title}</span><small>{steps.length ? cap(c.topic) : "Empty"}</small></button>
      {on && <div className="card-body">{steps.length ? <><ol>{steps.map((s, n) => <li key={n}>{s}</li>)}</ol>
        <p className="card-source">Quoted from {c.meta.from_item ? <Link to={readLink(c.meta.from_item, c.meta.from_path, c.meta.from_page)}>{c.source}</Link> : c.source}{c.content_date && `, ${c.content_date}`}{c.source_url && <span className="break"> {c.source_url}</span>}</p></>
        : <p>No instructions here yet. {admin ? "Open a trusted first-aid manual in the library and choose “Make quick card”, or edit this card and name its source." : "Ask an admin to add them from a trusted manual."}</p>}
        <div className="actions">{steps.length > 0 && <button onClick={() => { binder.add({ item_id: c.id, path: "", page: 0, to: 0, title: c.title }); toast("Added to the binder"); }}>Add to binder</button>}
          <Link className="button" to={`/?q=${encodeURIComponent(c.title)}`}>Search the library</Link>{admin && <button onClick={() => setEditing(c)}>Edit</button>}</div></div>}</li>; })}</ul>
    {admin && <button onClick={() => setEditing("new")}>Add a card</button>}
    {editing && <Dialog title={editing === "new" ? "Add a card" : "Edit card"} onClose={() => setEditing(undefined)}>
      <CardForm id={editing === "new" ? undefined : editing.id} start={editing === "new" ? { title: "", topic: "medical", steps: [], source: "", source_url: "", content_date: "" } : { ...editing, steps: editing.meta.steps, from_item: editing.meta.from_item, from_path: editing.meta.from_path, from_page: editing.meta.from_page }} done={() => { setEditing(undefined); load(); }} /></Dialog>}
  </main>;
}

type Start = { title: string; topic: string; steps: string[]; source: string; source_url: string; content_date: string; from_item?: number | null; from_path?: string; from_page?: number };
export function CardForm({ id, start, done }: { id?: number; start: Start; done: () => void }) {
  const [v, setV] = useState({ ...start, text: start.steps.join("\n") });
  const [sure, setSure] = useState(false);
  const body = () => ({ title: v.title, topic: v.topic, steps: v.text.split("\n"), source: v.source, source_url: v.source_url, content_date: v.content_date, from_item: v.from_item ?? null, from_path: v.from_path ?? "", from_page: v.from_page ?? 0 });
  return <form onSubmit={async (e) => { e.preventDefault(); if (await attempt(() => api(id ? `/cards/${id}` : "/cards", id ? "PUT" : "POST", body()))) done(); }}>
    <div className="row"><Field label="Title"><input required maxLength={120} value={v.title} onChange={(e) => setV({ ...v, title: e.target.value })} /></Field><Field label="Topic"><TopicSelect value={v.topic} onChange={(topic) => setV({ ...v, topic })} /></Field></div>
    <Field label="Steps" hint="One step per line. Copy the wording exactly from the source."><textarea rows={8} value={v.text} onChange={(e) => setV({ ...v, text: e.target.value })} /></Field>
    <Field label="Source"><input required={!!v.text.trim()} value={v.source} onChange={(e) => setV({ ...v, source: e.target.value })} placeholder="Manual title and page" /></Field>
    <Field label="Source address"><input type="url" value={v.source_url} onChange={(e) => setV({ ...v, source_url: e.target.value })} placeholder="Optional" /></Field>
    <div className="actions"><button className="primary">Save card</button>{id && (sure ? <Busy className="danger" onClick={async () => { if (await attempt(() => api(`/items/${id}`, "DELETE"))) done(); }}>Yes, delete this card</Busy> : <button type="button" className="quiet danger-text" onClick={() => setSure(true)}>Delete</button>)}</div></form>;
}
