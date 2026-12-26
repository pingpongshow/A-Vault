import { useState } from "react";
import { api, binder, Part, save } from "../api";
import { attempt, Busy, Empty, Field, Page } from "../ui";

export default function Binder() {
  const [parts, setParts] = useState<Part[]>(binder.get()), [title, setTitle] = useState("Field binder");
  const update = (p: Part[]) => { binder.set(p); setParts(p); };
  const move = (i: number, by: number) => { const p = [...parts]; const [x] = p.splice(i, 1); p.splice(i + by, 0, x); update(p); };
  return <Page title="Binder" lead="Pages to print and keep on paper. PDF pages print exactly; web pages print as text without pictures.">
    {!parts.length ? <Empty title="The binder is empty"><p>Choose “Add to binder” while reading a page, a note or an emergency card.</p></Empty> : <>
      <ol className="binder">{parts.map((p, i) => <li key={i}><span>{p.title}{p.page > 0 && `, page ${p.page}${p.to > p.page ? `–${p.to}` : ""}`}</span><div className="actions"><button className="quiet" disabled={!i} onClick={() => move(i, -1)}>Up<span className="hidden"> {p.title}</span></button><button className="quiet" disabled={i === parts.length - 1} onClick={() => move(i, 1)}>Down<span className="hidden"> {p.title}</span></button><button className="quiet" onClick={() => update(parts.filter((_, n) => n !== i))}>Remove<span className="hidden"> {p.title}</span></button></div></li>)}</ol>
      <Field label="Binder title"><input value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)} /></Field>
      <div className="actions"><Busy className="primary" onClick={() => attempt(async () => save(await api("/binder", "POST", { title: title || "Field binder", parts }), "binder.pdf"))}>Make PDF</Busy><button onClick={() => update([])}>Clear the binder</button></div></>}
  </Page>;
}
