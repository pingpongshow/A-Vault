import "maplibre-gl/dist/maplibre-gl.css";
import * as maplibre from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";
import { layers, namedFlavor } from "@protomaps/basemaps";
import { Protocol } from "pmtiles";
import { useEffect, useRef, useState } from "react";
import { api, bytes, cap, Item } from "../api";
import { attempt, Busy, Dialog, Field, Page, Problem, toast, useLoad, useRole } from "../ui";
import { REGIONS } from "../regions";

const protocol = new Protocol();
maplibre.setWorkerUrl(workerUrl);
maplibre.addProtocol("pmtiles", protocol.tile);
const KINDS = ["water", "cache", "rally", "shelter", "medical", "danger", "other"];
type Pin = { id?: number; name: string; kind: string; lat: number; lon: number; notes: string };

export default function MapPage() {
  const role = useRole(), member = role !== "guest";
  const maps = useLoad<Item[]>("/items?kind=map"), pins = useLoad<Pin[]>(member ? "/pins" : null);
  const [chosen, setChosen] = useState<number>(), [editing, setEditing] = useState<Pin>(), [adding, setAdding] = useState(false), [placing, setPlacing] = useState(false);
  const box = useRef<HTMLDivElement>(null), map = useRef<maplibre.Map>(null), marks = useRef<maplibre.Marker[]>([]), place = useRef(false), file = useRef<HTMLInputElement>(null);
  place.current = placing;
  const current = maps.data?.find((m) => m.id === chosen) ?? maps.data?.[0];
  const ready = !!maps.data;

  useEffect(() => {
    if (!ready || !box.current) return;
    const dark = matchMedia("(prefers-color-scheme: dark)").matches, base = location.origin;
    const style: any = current ? { version: 8, glyphs: `${base}/map/fonts/{fontstack}/{range}.pbf`, sprite: `${base}/map/sprites/${dark ? "dark" : "light"}`,
      sources: { base: { type: "vector", url: `pmtiles://${base}/api/items/${current.id}/file`, attribution: "© OpenStreetMap" } }, layers: layers("base", namedFlavor(dark ? "dark" : "light"), { lang: "en" }) }
      : { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": dark ? "#1b2420" : "#dfe5de" } }] };
    const m = new maplibre.Map({ container: box.current, style, center: [-98, 39], zoom: 3, attributionControl: { compact: true } });
    if (current?.meta.bbox) m.fitBounds(current.meta.bbox, { animate: false, padding: 20 });
    else if (current) protocol.get(`${base}/api/items/${current.id}/file`)?.getHeader().then((h) => m.fitBounds([h.minLon, h.minLat, h.maxLon, h.maxLat], { animate: false })).catch(() => {});
    m.addControl(new maplibre.NavigationControl()); m.addControl(new maplibre.ScaleControl({ unit: "imperial" }));
    if (isSecureContext) m.addControl(new maplibre.GeolocateControl({ trackUserLocation: true }));
    m.on("click", (e) => { if (place.current) { setPlacing(false); setEditing({ name: "", kind: "water", lat: +e.lngLat.lat.toFixed(6), lon: +e.lngLat.lng.toFixed(6), notes: "" }); } });
    map.current = m;
    return () => { m.remove(); map.current = null; };
  }, [ready, current?.id]); // eslint-disable-line
  useEffect(() => {
    marks.current.forEach((m) => m.remove());
    if (!map.current) return;
    marks.current = (pins.data ?? []).map((p) => { const e = document.createElement("button"); e.className = "pin"; e.dataset.kind = p.kind; e.type = "button"; e.title = p.name; e.setAttribute("aria-label", `${p.name}, ${p.kind}`); e.onclick = (x) => { x.stopPropagation(); setEditing(p); }; return new maplibre.Marker({ element: e, anchor: "bottom" }).setLngLat([p.lon, p.lat]).addTo(map.current!); });
  }, [pins.data, ready, current?.id]);
  useEffect(() => { if (map.current) map.current.getCanvas().style.cursor = placing ? "crosshair" : ""; }, [placing]);

  return <Page title="Map" wide actions={<>{(maps.data?.length ?? 0) > 1 && <select aria-label="Map" value={current?.id} onChange={(e) => setChosen(+e.target.value)}>{maps.data!.map((m) => <option key={m.id} value={m.id}>{m.title}</option>)}</select>}
    {member && <><button onClick={() => file.current?.click()}>Import GPX</button><a className="button" href="/api/pins.gpx">Export GPX</a><button className={placing ? "primary" : ""} aria-pressed={placing} onClick={() => setPlacing(!placing)}>{placing ? "Click the map" : "Add pin"}</button></>}{role === "admin" && <button className="primary" onClick={() => setAdding(true)}>Add a map</button>}</>}>
    <input ref={file} type="file" accept=".gpx" hidden onChange={async (e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) await attempt(async () => { const r = await api("/pins.gpx", "POST", f as Blob); toast(`${r.added} pins added`); pins.load(); }); }} />
    <Problem text={maps.error || pins.error} />
    {maps.data && !maps.data.length && <p className="notice">No map is installed, so pins show on a blank background. {role === "admin" ? "Choose “Add a map” to fetch your region." : "Ask an admin to add one."}</p>}
    <div className="map" ref={box} />
    {member && !!pins.data?.length && <><h2>Pins</h2><ul className="plain">{pins.data.map((p) => <li key={p.id}><button className="link" onClick={() => map.current?.flyTo({ center: [p.lon, p.lat], zoom: 13 })}>{p.name}</button><span className="muted">{cap(p.kind)}, {p.lat.toFixed(5)}, {p.lon.toFixed(5)}</span><button className="quiet" onClick={() => setEditing(p)}>Edit<span className="hidden"> {p.name}</span></button></li>)}</ul></>}
    {editing && <Dialog title={editing.id ? "Edit pin" : "Add pin"} onClose={() => setEditing(undefined)}><PinForm start={editing} done={() => { setEditing(undefined); pins.load(); }} /></Dialog>}
    {adding && <Dialog title="Add a map" onClose={() => setAdding(false)}><AddMap view={() => map.current?.getBounds()} done={() => setAdding(false)} /></Dialog>}
  </Page>;
}
function PinForm({ start, done }: { start: Pin; done: () => void }) {
  const [v, setV] = useState(start), [sure, setSure] = useState(false);
  const { id, ...rest } = v;
  return <form onSubmit={async (e) => { e.preventDefault(); if (await attempt(() => api(id ? `/pins/${id}` : "/pins", id ? "PUT" : "POST", { name: rest.name, kind: rest.kind, notes: rest.notes, lat: +rest.lat, lon: +rest.lon }))) done(); }}>
    <div className="row"><Field label="Name"><input required autoFocus maxLength={120} value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></Field><Field label="Kind"><select value={v.kind} onChange={(e) => setV({ ...v, kind: e.target.value })}>{KINDS.map((k) => <option key={k} value={k}>{cap(k)}</option>)}</select></Field></div>
    <div className="row"><Field label="Latitude"><input type="number" step="any" min={-90} max={90} required value={v.lat} onChange={(e) => setV({ ...v, lat: e.target.value as any })} /></Field><Field label="Longitude"><input type="number" step="any" min={-180} max={180} required value={v.lon} onChange={(e) => setV({ ...v, lon: e.target.value as any })} /></Field></div>
    <Field label="Notes"><textarea rows={3} value={v.notes} onChange={(e) => setV({ ...v, notes: e.target.value })} /></Field>
    <div className="actions"><button className="primary">Save pin</button>{id && (sure ? <Busy className="danger" onClick={async () => { if (await attempt(() => api(`/pins/${id}`, "DELETE"))) done(); }}>Yes, delete</Busy> : <button type="button" className="quiet danger-text" onClick={() => setSure(true)}>Delete</button>)}</div></form>;
}
function AddMap({ view, done }: { view: () => maplibre.LngLatBounds | undefined; done: () => void }) {
  const [name, setName] = useState(""), [box, setBox] = useState(["", "", "", ""]), [zoom, setZoom] = useState(14), [size, setSize] = useState<number>();
  const body = { name: name || "My area", bbox: box.map(Number), maxzoom: zoom, size: size ?? 0 };
  const set = (b: (string | number)[], n?: string) => { setBox(b.map(String)); if (n) setName(n); setSize(undefined); };
  const filled = box.every((x) => x !== "");
  return <><p>Fetches one region of OpenStreetMap to keep on this server.</p>
    <Field label="Region"><select defaultValue="" onChange={(e) => { const r = REGIONS.find((x) => x[0] === e.target.value); if (r) set(r[1], r[0]); }}><option value="">Choose a region, or set the edges below</option>{REGIONS.map((r) => <option key={r[0]}>{r[0]}</option>)}</select></Field>
    <button onClick={() => { const b = view(); if (b) set([b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map((x) => x.toFixed(4))); }}>Use the area on screen</button>
    <Field label="Name"><input maxLength={120} value={name} onChange={(e) => setName(e.target.value)} placeholder="My area" /></Field>
    <div className="row">{["West", "South", "East", "North"].map((l, i) => <Field key={l} label={l}><input type="number" step="any" value={box[i]} onChange={(e) => set(box.map((x, n) => (n === i ? e.target.value : x)))} /></Field>)}</div>
    <Field label="Detail"><select value={zoom} onChange={(e) => { setZoom(+e.target.value); setSize(undefined); }}><option value={10}>Towns and main roads</option><option value={12}>Most roads</option><option value={14}>Streets and trails</option><option value={15}>Everything, including buildings</option></select></Field>
    {size !== undefined && <p>This map takes about <b>{bytes(size)}</b>.</p>}
    <div className="actions">{size === undefined ? <Busy className="primary" disabled={!filled} onClick={() => attempt(async () => setSize((await api("/maps/estimate", "POST", body)).size))}>Work out the size</Busy> : <Busy className="primary" onClick={async () => { if (await attempt(() => api("/maps", "POST", body), "Fetching the map. Follow it under Activity.")) done(); }}>Download map</Busy>}</div></>;
}
