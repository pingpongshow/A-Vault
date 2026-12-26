import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, binder, Item, readLink, when } from "../api";
import { attempt, Busy, Dialog, Field, Page, Problem, toast, TopicSelect, useLoad, useMe } from "../ui";

export default function Notes() {
  const { data, error, load } = useLoad<Item[]>("/notes");
  const marks = useLoad<any[]>("/bookmarks");
  const { me } = useMe();
  const [editing, setEditing] = useState<Item | "new">();
  useEffect(() => { if (data && location.hash) document.querySelector(location.hash.replace(/[^#\w-]/g, ""))?.scrollIntoView(); }, [data]);
  return <Page title="Notes and bookmarks" lead="Everyone who signs in can read notes. Bookmarks are yours alone." actions={<button className="primary" onClick={() => setEditing("new")}>Write a note</button>}>
    <Problem text={error} />
    {data && !data.length && <p className="muted">No notes yet. Write one here, or choose Note while reading.</p>}
    <ul className="notes">{data?.map((n) => <li key={n.id} id={`note-${n.id}`}><h2>{n.title}</h2><p className="prose">{n.meta.body}</p>
      <p className="muted">{n.author ?? "Former user"}, {when(n.updated)}{n.meta.about_item && <>, about <Link to={readLink(n.meta.about_item, n.meta.about_path, n.meta.about_page)}>{n.meta.about_title}{n.meta.about_page > 0 && `, page ${n.meta.about_page}`}</Link></>}</p>
      <div className="actions">{(me.user?.role === "admin" || n.created_by === me.user?.id) && <button onClick={() => setEditing(n)}>Edit</button>}<button onClick={() => { binder.add({ item_id: n.id, path: "", page: 0, to: 0, title: n.title }); toast("Added to the binder"); }}>Add to binder</button></div></li>)}</ul>
    <h2>Bookmarks</h2><Problem text={marks.error} />
    {marks.data && !marks.data.length && <p className="muted">Choose Bookmark while reading to keep a page here.</p>}
    <ul className="plain">{marks.data?.map((b) => <li key={b.id}><Link to={readLink(b.item_id, b.path, b.page)}>{b.title}</Link>{b.item_title !== b.title && <span className="muted">{b.item_title}</span>}<button className="quiet" onClick={async () => { if (await attempt(() => api(`/bookmarks/${b.id}`, "DELETE"))) marks.load(); }}>Remove<span className="hidden"> {b.title}</span></button></li>)}</ul>
    {editing && <Dialog title={editing === "new" ? "Write a note" : "Edit note"} onClose={() => setEditing(undefined)}><NoteForm note={editing === "new" ? undefined : editing} done={() => { setEditing(undefined); load(); }} /></Dialog>}
  </Page>;
}
function NoteForm({ note, done }: { note?: Item; done: () => void }) {
  const [title, setTitle] = useState(note?.title ?? ""), [body, setBody] = useState(note?.meta.body ?? ""), [topic, setTopic] = useState(note?.topic ?? "reference"), [sure, setSure] = useState(false);
  const m = note?.meta ?? {};
  return <form onSubmit={async (e) => { e.preventDefault(); if (await attempt(() => api(note ? `/notes/${note.id}` : "/notes", note ? "PUT" : "POST", { title, body, topic, about_item: m.about_item ?? null, about_path: m.about_path ?? "", about_page: m.about_page ?? 0 }), "Note saved")) done(); }}>
    <Field label="Title"><input required autoFocus maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} /></Field><Field label="Topic"><TopicSelect value={topic} onChange={setTopic} /></Field>
    <Field label="Note"><textarea rows={10} value={body} onChange={(e) => setBody(e.target.value)} /></Field>
    <div className="actions"><button className="primary">Save note</button>{note && (sure ? <Busy className="danger" onClick={async () => { if (await attempt(() => api(`/notes/${note.id}`, "DELETE"))) done(); }}>Yes, delete this note</Busy> : <button type="button" className="quiet danger-text" onClick={() => setSure(true)}>Delete</button>)}</div></form>;
}
