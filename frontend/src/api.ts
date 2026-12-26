export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function api<T = any>(path: string, method = "GET", body?: unknown): Promise<T> {
  const raw = body instanceof Blob;
  let reply: Response;
  try {
    reply = await fetch("/api" + path, {
      method,
      headers: { "X-AVault": "1", ...(body !== undefined && !raw ? { "Content-Type": "application/json" } : {}) },
      body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "A-Vault isn't answering. Check that it is running and that you are on its network.");
  }
  if (!reply.ok) throw new ApiError(reply.status, await explain(reply));
  return reply.headers.get("content-type")?.includes("json") ? reply.json() : (reply.blob() as any);
}

async function explain(reply: Response): Promise<string> {
  try {
    const { detail } = await reply.json();
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((d) => `${String(d.loc?.at(-1) ?? "").replaceAll("_", " ")}: ${d.msg}`).join(". ");
  } catch { /* not JSON */ }
  return `Something went wrong (${reply.status}).`;
}

export function upload(file: File, topic: string, onProgress: (part: number) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("PUT", `/api/uploads?name=${encodeURIComponent(file.name)}&topic=${topic}`);
    x.setRequestHeader("X-AVault", "1");
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => {
      if (x.status < 300) return resolve();
      let message = `The upload failed (${x.status}).`;
      try { message = JSON.parse(x.responseText).detail ?? message; } catch { /* keep the default */ }
      reject(new Error(message));
    };
    x.onerror = () => reject(new Error("The connection dropped during the upload."));
    x.send(file);
  });
}

export function save(blob: Blob, name: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 60_000);
}

export type User = { id: number | null; name: string; role: "admin" | "reader" | "guest" };
export type Me = { user: User | null; setup: boolean; version: string; name: string; topics: string[]; content_port: number; content_origin: string };
export type Item = {
  id: number; kind: "pdf" | "dataset" | "site" | "map" | "note" | "card"; title: string; topic: string; source: string; source_url: string;
  license: string; content_date: string; size: number; pages: number; status: string; error: string; health: string; has_index: number;
  created: number; updated: number; created_by: number | null; book?: string; author?: string; meta: any;
};
export type Hit = {
  item_id: number; kind: Item["kind"]; topic: string; item_title: string; source: string; date: string; title: string; path: string; page: number;
  snippet: [string, boolean][];
};
export type Job = { id: number; kind: string; title: string; state: string; want: string; progress: number; detail: string; error: string };
export type Entry = { key: string; title: string; summary: string; size: number; date: string; articles: number; topic: string; flavour: string; indexed: boolean; state: "available" | "downloading" | "installed" | "update" };

export const KIND: Record<string, string> = { pdf: "PDF", dataset: "Dataset", site: "Website", map: "Map", note: "Note", card: "Quick card" };
export const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
export function bytes(n: number) {
  if (n >= 1e12) return (n / 1e12).toFixed(2) + " TB";
  if (n >= 1e9) return (n / 1e9).toFixed(n >= 1e10 ? 0 : 1) + " GB";
  if (n >= 1e6) return (n / 1e6).toFixed(n >= 1e7 ? 0 : 1) + " MB";
  return Math.max(1, Math.round(n / 1e3)) + " KB";
}
export const when = (seconds: number) => (seconds ? new Date(seconds * 1000).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "Never");
export const readLink = (id: number, path = "", page = 0, q = "") => {
  const p = new URLSearchParams();
  if (path) p.set("path", path);
  if (page) p.set("page", String(page));
  if (q) p.set("q", q);
  return `/read/${id}${p.size ? "?" + p : ""}`;
};

/** The binder is a personal list of pages to print, kept in this browser. */
export type Part = { item_id: number; path: string; page: number; to: number; title: string };
export const binder = {
  get: (): Part[] => { try { return JSON.parse(localStorage.getItem("binder") || "[]"); } catch { return []; } },
  set: (parts: Part[]) => { localStorage.setItem("binder", JSON.stringify(parts)); window.dispatchEvent(new Event("binder")); },
  add: (part: Part) => binder.set([...binder.get(), part]),
};
