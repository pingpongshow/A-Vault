import { useEffect, useState } from "react";
import { api, bytes, KIND, when } from "../api";
import { attempt, Busy, Field, Page, Problem, toast, useLoad, useMe } from "../ui";

export default function Settings() { return <Page title="Settings"><Health /><Copies /><People /><General /></Page>; }

function Health() {
  const { data, error, load } = useLoad("/health", 10000);
  if (!data) return <Problem text={error} />;
  const used = data.disk.total - data.disk.free;
  return <section><h2>Storage and health</h2><dl className="figures"><div><dt>Free space</dt><dd>{bytes(data.disk.free)}</dd></div><div><dt>Files last checked</dt><dd>{when(data.last_scrub)}</dd></div><div><dt>Last backup</dt><dd>{when(data.last_backup)}</dd></div></dl>
    <p className="muted">{bytes(used)} of {bytes(data.disk.total)} used on this disk. {data.kinds.map((k: any) => `${KIND[k.kind]}: ${k.n}, ${bytes(k.size)}`).join(". ")}{data.kinds.length > 0 && ". "}Search index and database: {bytes(data.database)}.</p>
    {data.problems.length > 0 && <ul className="jobs">{data.problems.map((p: any) => <li key={p.id}><div><b>{p.title}</b><p className="bad">{p.health && p.health !== "ok" ? `The file is ${p.health}.` : p.error}</p></div></li>)}</ul>}
    <div className="actions"><Busy onClick={() => attempt(() => api("/health/scrub", "POST"), "Checking every file")}>Check every file</Busy><Busy onClick={() => attempt(() => api("/health/backup", "POST"), "Backing up").then(load)}>Back up now</Busy></div>
    <p className="muted">Backups hold accounts, notes, supplies, pins and the search index. Copy the data folder as well to keep the library files.</p></section>;
}
function Copies() {
  const { data, load } = useLoad<any[]>("/exports", 10000);
  if (!data?.length) return null;
  return <section><h2>USB copies</h2><p>Unzip a copy onto a USB drive, then open <code>OPEN-ME.html</code> on any computer.</p><ul className="plain">{data.map((e) => <li key={e.name}><a href={`/api/exports/${e.name}`}>{e.name}</a><span className="muted">{bytes(e.size)}</span><button className="quiet" onClick={async () => { if (await attempt(() => api(`/exports/${e.name}`, "DELETE"), "Copy deleted")) load(); }}>Delete</button></li>)}</ul></section>;
}
function People() {
  const { data, load } = useLoad<any[]>("/users");
  const { me } = useMe();
  const [v, setV] = useState({ name: "", password: "", role: "reader" }), [change, setChange] = useState<number>(), [next, setNext] = useState(""), [sure, setSure] = useState<number>();
  return <section><h2>People</h2><ul className="plain">{data?.map((u) => <li key={u.id}><b>{u.name}</b><span className="muted">{u.role === "admin" ? "Admin" : "Reader"}</span>
    {change === u.id ? <form className="row end" onSubmit={async (e) => { e.preventDefault(); if (await attempt(() => api(`/users/${u.id}/password`, "PUT", { password: next }), "Password changed")) { setChange(undefined); setNext(""); } }}><input type="password" autoFocus minLength={10} required aria-label="New password" placeholder="New password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} /><button>Save</button></form> : <button className="quiet" onClick={() => { setChange(u.id); setNext(""); }}>Change password</button>}
    {u.id !== me.user?.id && (sure === u.id ? <Busy className="danger" onClick={async () => { if (await attempt(() => api(`/users/${u.id}`, "DELETE"), "Account deleted")) load(); }}>Yes, delete {u.name}</Busy> : <button className="quiet danger-text" onClick={() => setSure(u.id)}>Delete</button>)}</li>)}</ul>
    <form onSubmit={async (e) => { e.preventDefault(); if (await attempt(() => api("/users", "POST", v), `${v.name} can now sign in`)) { setV({ name: "", password: "", role: "reader" }); load(); } }}><h3>Add someone</h3><div className="row"><Field label="Name"><input required maxLength={60} autoComplete="off" value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></Field><Field label="Password"><input required type="password" minLength={10} autoComplete="new-password" value={v.password} onChange={(e) => setV({ ...v, password: e.target.value })} /></Field><Field label="Access"><select value={v.role} onChange={(e) => setV({ ...v, role: e.target.value })}><option value="reader">Reader</option><option value="admin">Admin</option></select></Field></div><button>Add person</button></form></section>;
}
function General() {
  const { data } = useLoad("/settings");
  const { reload } = useMe();
  const [v, setV] = useState<any>();
  useEffect(() => { if (data) setV({ ...data, crawl_allow_hosts: data.crawl_allow_hosts.join("\n") }); }, [data]);
  if (!v) return null;
  const num = (k: string, step = "1") => ({ type: "number", step, value: v[k], onChange: (e: any) => setV({ ...v, [k]: e.target.value }) });
  const save = async () => { if (await attempt(() => api("/settings", "PUT", { ...v, crawl_allow_hosts: v.crawl_allow_hosts.split("\n") }))) { toast("Settings saved"); reload(); } };
  return <section><h2>General</h2><Field label="Name of this vault"><input maxLength={60} value={v.vault_name} onChange={(e) => setV({ ...v, vault_name: e.target.value })} /></Field>
    <label className="check"><input type="checkbox" checked={v.guest_access} onChange={(e) => setV({ ...v, guest_access: e.target.checked })} /> Let anyone on the network read without signing in</label><p className="muted">Guests never see notes, supplies or map pins.</p>
    <div className="row"><Field label="People in the household"><input min={1} {...num("household")} /></Field><Field label="Water each (L a day)"><input min={0.1} {...num("water_l_per_day", "0.1")} /></Field><Field label="Food each (kcal a day)"><input min={1} {...num("kcal_per_day")} /></Field></div>
    <div className="row"><Field label="Keep free (GB)" hint="Downloads stop before the disk gets this full."><input min={1} {...num("min_free_gb", "any")} /></Field><Field label="Check files every (days)" hint="0 turns this off."><input min={0} max={365} {...num("scrub_days")} /></Field><Field label="Dataset language" hint="Three letters, such as eng or spa. Update the dataset list afterwards."><input maxLength={3} value={v.catalog_lang} onChange={(e) => setV({ ...v, catalog_lang: e.target.value })} /></Field></div>
    <Field label="Private hosts the crawler may visit" hint="One name or address per line. The crawler refuses everything else on your home network."><textarea rows={3} value={v.crawl_allow_hosts} onChange={(e) => setV({ ...v, crawl_allow_hosts: e.target.value })} /></Field>
    <Busy className="primary" onClick={save}>Save settings</Busy></section>;
}
