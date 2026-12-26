import { useRef, useState } from "react";
import { api } from "../api";
import { attempt, Dialog, Field, Page, Problem, toast, useLoad, useRole } from "../ui";

export default function Radio() {
  const { data, error, load } = useLoad<any[]>("/frequencies");
  const [find, setFind] = useState(""), [adding, setAdding] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const member = useRole() !== "guest";
  const words = find.toLowerCase().split(/\s+/).filter(Boolean);
  const list = data?.filter((f) => words.every((w) => Object.values(f).join(" ").toLowerCase().includes(w)));
  return <Page title="Radio" wide lead="Local repeaters and frequencies." actions={member && <><button onClick={() => file.current?.click()}>Import CSV</button><button className="primary" onClick={() => setAdding(true)}>Add frequency</button></>}>
    <input ref={file} type="file" accept=".csv,text/csv" hidden onChange={async (e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) await attempt(async () => { const r = await api("/frequencies.csv", "POST", f as Blob); toast(`${r.added} frequencies added`); load(); }); }} />
    <Problem text={error} />
    {data && !data.length ? <p className="muted">No frequencies yet. Import a CHIRP export, or any CSV with a Frequency column in MHz.</p> : <>
      <div className="filters"><input type="search" aria-label="Filter frequencies" placeholder="Filter by name, place or number" value={find} onChange={(e) => setFind(e.target.value)} /></div>
      <div className="scroll"><table><thead><tr><th>Name</th><th className="num">MHz</th><th className="num">Offset</th><th>Tone</th><th>Mode</th><th>Place</th><th>Notes</th>{member && <th><span className="hidden">Remove</span></th>}</tr></thead><tbody>{list?.map((f) => <tr key={f.id}><td>{f.name}</td><td className="num">{f.mhz.toFixed(4)}</td><td className="num">{f.offset_mhz ? (f.offset_mhz > 0 ? "+" : "") + f.offset_mhz : ""}</td><td>{f.tone}</td><td>{f.mode}</td><td>{f.location}</td><td>{f.notes}</td>{member && <td><button className="quiet" onClick={async () => { if (await attempt(() => api(`/frequencies/${f.id}`, "DELETE"))) load(); }}>Remove<span className="hidden"> {f.name}</span></button></td>}</tr>)}</tbody></table></div></>}
    {adding && <Dialog title="Add frequency" onClose={() => setAdding(false)}><form onSubmit={async (e) => { e.preventDefault(); const v: any = Object.fromEntries(new FormData(e.currentTarget)); v.mhz = +v.mhz; v.offset_mhz = +v.offset_mhz || 0; if (await attempt(() => api("/frequencies", "POST", v))) { setAdding(false); load(); } }}>
      <Field label="Name"><input name="name" required autoFocus maxLength={120} /></Field><div className="row"><Field label="Frequency (MHz)"><input name="mhz" type="number" step="any" min="0.001" required /></Field><Field label="Offset (MHz)"><input name="offset_mhz" type="number" step="any" /></Field></div>
      <div className="row"><Field label="Tone"><input name="tone" /></Field><Field label="Mode"><input name="mode" defaultValue="FM" /></Field></div><Field label="Place"><input name="location" /></Field><Field label="Notes"><input name="notes" /></Field><button className="primary">Save</button></form></Dialog>}
  </Page>;
}
