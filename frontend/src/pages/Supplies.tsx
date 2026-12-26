import { useState } from "react";
import { api, cap } from "../api";
import { attempt, Busy, Dialog, Field, Page, Problem, useLoad } from "../ui";

const KINDS = ["water", "food", "medicine", "fuel", "gear"];
const blank = { name: "", category: "food", quantity: 1, unit: "", per_unit: 0, daily_use: 0, minimum: 0, expires: "", location: "", notes: "" };
type Supply = typeof blank & { id?: number; days?: number | null };
const soon = (s: Supply) => (s.expires ? Math.ceil((new Date(s.expires + "T00:00").getTime() - Date.now()) / 864e5) : Infinity);

export default function Supplies() {
  const { data, error, load } = useLoad("/supplies");
  const [editing, setEditing] = useState<Supply>(), [show, setShow] = useState("");
  const list: Supply[] = (data?.supplies ?? []).filter((s: Supply) => !show || s.category === show);
  const warn = (data?.supplies ?? []).filter((s: Supply) => soon(s) <= 60 || (s.minimum > 0 && s.quantity < s.minimum));
  return <Page title="Supplies" wide lead={data && `For ${data.household} ${data.household === 1 ? "person" : "people"}, at ${data.water_l_per_day} L of water and ${data.kcal_per_day} kcal each per day.`} actions={<button className="primary" onClick={() => setEditing({ ...blank })}>Add supply</button>}>
    <Problem text={error} />
    {data && <dl className="figures"><div><dt>Water lasts</dt><dd>{data.water_days} days</dd></div><div><dt>Food lasts</dt><dd>{data.food_days} days</dd></div><div className={warn.length ? "warn" : ""}><dt>Need attention</dt><dd>{warn.length}</dd></div></dl>}
    <div className="filters"><select aria-label="Category" value={show} onChange={(e) => setShow(e.target.value)}><option value="">All categories</option>{KINDS.map((k) => <option key={k} value={k}>{cap(k)}</option>)}</select></div>
    {data && !data.supplies.length ? <p className="muted">Nothing listed yet. Add what you have stored to see how long it lasts.</p> :
      <div className="scroll"><table><thead><tr><th>Item</th><th>Category</th><th className="num">Amount</th><th>Lasts</th><th>Expires</th><th>Where</th><th><span className="hidden">Edit</span></th></tr></thead><tbody>{list.map((s) => { const d = soon(s); return <tr key={s.id}><td>{s.name}{s.notes && <small>{s.notes}</small>}</td><td>{cap(s.category)}</td><td className="num">{s.quantity} {s.unit}{s.minimum > 0 && s.quantity < s.minimum && <small className="bad">Below {s.minimum}</small>}</td><td>{s.days != null ? `${s.days} days` : ""}</td><td>{s.expires}{d < 0 ? <small className="bad">Expired</small> : d <= 60 ? <small className="bad">In {d} days</small> : null}</td><td>{s.location}</td><td><button className="quiet" onClick={() => setEditing(s)}>Edit<span className="hidden"> {s.name}</span></button></td></tr>; })}</tbody></table></div>}
    {editing && <Dialog title={editing.id ? "Edit supply" : "Add supply"} onClose={() => setEditing(undefined)}><SupplyForm start={editing} done={() => { setEditing(undefined); load(); }} /></Dialog>}
  </Page>;
}
function SupplyForm({ start, done }: { start: Supply; done: () => void }) {
  const [v, setV] = useState(start), [sure, setSure] = useState(false);
  const text = (k: keyof Supply) => ({ value: String(v[k] ?? ""), onChange: (e: any) => setV({ ...v, [k]: e.target.value }) });
  const number = (k: keyof Supply) => ({ type: "number", min: 0, step: "any", value: String(v[k] ?? 0), onChange: (e: any) => setV({ ...v, [k]: e.target.value === "" ? 0 : +e.target.value }) });
  const { id, days, ...rest } = v as any; delete rest.updated;
  return <form onSubmit={async (e) => { e.preventDefault(); if (await attempt(() => api(id ? `/supplies/${id}` : "/supplies", id ? "PUT" : "POST", rest))) done(); }}>
    <div className="row"><Field label="Name"><input required autoFocus maxLength={120} {...text("name")} /></Field><Field label="Category"><select {...text("category")}>{KINDS.map((k) => <option key={k} value={k}>{cap(k)}</option>)}</select></Field></div>
    <div className="row"><Field label="Amount"><input {...number("quantity")} /></Field><Field label="Unit"><input maxLength={30} placeholder="cans, jugs, tablets" {...text("unit")} /></Field></div>
    {v.category === "water" && <Field label="Litres in each unit" hint="One US gallon is 3.8 L."><input {...number("per_unit")} /></Field>}
    {v.category === "food" && <Field label="Calories (kcal) in each unit" hint="Counts toward how long food lasts."><input {...number("per_unit")} /></Field>}
    {v.category !== "water" && v.category !== "food" && <Field label="Used per day" hint="Leave at 0 if it isn't used up daily."><input {...number("daily_use")} /></Field>}
    <div className="row"><Field label="Expires"><input type="date" {...text("expires")} /></Field><Field label="Keep at least"><input {...number("minimum")} /></Field></div>
    <Field label="Where it is"><input maxLength={120} {...text("location")} /></Field><Field label="Notes"><input {...text("notes")} /></Field>
    <div className="actions"><button className="primary">Save</button>{id && (sure ? <Busy className="danger" onClick={async () => { if (await attempt(() => api(`/supplies/${id}`, "DELETE"))) done(); }}>Yes, delete</Busy> : <button type="button" className="quiet danger-text" onClick={() => setSure(true)}>Delete</button>)}</div></form>;
}
