import "@fontsource/barlow/400.css";
import "@fontsource/barlow/500.css";
import "@fontsource/barlow/600.css";
import "@fontsource/barlow-condensed/600.css";
import "./style.css";
import { FormEvent, lazy, Suspense, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { api, binder, Me } from "./api";
import { Field, MeContext, Problem, Toasts, useRole } from "./ui";
import Home from "./pages/Home";
import Library from "./pages/Library";
import Reader from "./pages/Reader";
import Emergency from "./pages/Emergency";
import Notes from "./pages/Notes";
import Binder from "./pages/Binder";
import Supplies from "./pages/Supplies";
import Calculators from "./pages/Calculators";
import Radio from "./pages/Radio";
import Add from "./pages/Add";
import Activity from "./pages/Activity";
import Settings from "./pages/Settings";
const MapPage = lazy(() => import("./pages/Map"));

function Nav() {
  const role = useRole();
  const [open, setOpen] = useState(false);
  const [count, setCount] = useState(binder.get().length);
  const place = useLocation();
  useEffect(() => setOpen(false), [place]);
  useEffect(() => { const f = () => setCount(binder.get().length); addEventListener("binder", f); addEventListener("storage", f); return () => { removeEventListener("binder", f); removeEventListener("storage", f); }; }, []);
  const member = role !== "guest";
  return <nav className={open ? "nav open" : "nav"} aria-label="Main">
    <div className="nav-top"><NavLink to="/" className="brand"><img src="/icon.svg" alt="" width="26" height="26" />A-Vault</NavLink>
      <NavLink to="/emergency" className="sos short">Emergency</NavLink>
      <button type="button" className="menu" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Close" : "Menu"}</button></div>
    <div className="nav-links">
      <NavLink to="/" end>Search</NavLink><NavLink to="/library">Library</NavLink><NavLink to="/map">Map</NavLink>
      {member && <NavLink to="/notes">Notes and bookmarks</NavLink>}
      <NavLink to="/binder">Binder{count > 0 && <b>{count}</b>}</NavLink>
      {member && <NavLink to="/supplies">Supplies</NavLink>}
      <NavLink to="/calculators">Calculators</NavLink><NavLink to="/radio">Radio</NavLink>
      {role === "admin" && <><span className="nav-gap" /><NavLink to="/add">Add content</NavLink><NavLink to="/activity">Activity</NavLink><NavLink to="/settings">Settings</NavLink></>}
      <NavLink to="/emergency" className="sos">Emergency</NavLink>
      <Account />
    </div>
  </nav>;
}

function Account() {
  const role = useRole();
  return role === "guest" ? <NavLink to="/sign-in">Sign in</NavLink>
    : <button type="button" className="signout" onClick={async () => { await api("/logout", "POST"); location.href = "/"; }}>Sign out</button>;
}

function Door({ me, done }: { me: Me; done: () => void }) {
  const [name, setName] = useState(""), [password, setPassword] = useState(""), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const go = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError("");
    try { await api(me.setup ? "/setup" : "/login", "POST", me.setup ? { name, password, role: "admin" } : { name, password }); done(); }
    catch (x: any) { setError(x.message); } finally { setBusy(false); }
  };
  return <main className="door"><form onSubmit={go}>
    <img src="/icon.svg" alt="" width="52" height="52" /><h1>{me.setup ? "Set up A-Vault" : me.name}</h1>
    <p>{me.setup ? "Create the admin account. It adds content and manages everyone else's access." : "Sign in to open the library."}</p>
    <Field label="Name"><input required autoFocus maxLength={60} autoComplete="username" value={name} onChange={(e) => setName(e.target.value)} /></Field>
    <Field label="Password" hint={me.setup ? "At least 10 characters. There is no email reset, so write it down somewhere safe." : undefined}>
      <input required type="password" minLength={me.setup ? 10 : 1} autoComplete={me.setup ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
    <Problem text={error} /><button className="primary" disabled={busy}>{me.setup ? "Create account" : "Sign in"}</button>
  </form></main>;
}

function App() {
  const [me, setMe] = useState<Me>(), [error, setError] = useState("");
  const reload = useCallback(() => { api<Me>("/me").then((m) => { setMe(m); setError(""); }, (e) => setError(e.message)); }, []);
  useEffect(reload, [reload]);
  if (!me) return <main className="door">{error ? <div><Problem text={error} /><button onClick={reload}>Try again</button></div> : null}</main>;
  if (!me.user) return <Door me={me} done={reload} />;
  const admin = me.user.role === "admin", member = me.user.role !== "guest";
  return <MeContext.Provider value={{ me, reload }}><BrowserRouter>
    <Nav />
    <Suspense fallback={<main className="page" />}><Routes>
      <Route path="/" element={<Home />} /><Route path="/library" element={<Library />} /><Route path="/read/:id" element={<Reader />} />
      <Route path="/emergency" element={<Emergency />} /><Route path="/map" element={<MapPage />} /><Route path="/binder" element={<Binder />} />
      <Route path="/calculators" element={<Calculators />} /><Route path="/radio" element={<Radio />} />
      {member && <><Route path="/notes" element={<Notes />} /><Route path="/supplies" element={<Supplies />} /></>}
      {admin && <><Route path="/add/:tab?" element={<Add />} /><Route path="/activity" element={<Activity />} /><Route path="/settings" element={<Settings />} /></>}
      {!member && <Route path="/sign-in" element={<Door me={me} done={() => { location.href = "/"; }} />} />}
      <Route path="*" element={<Home />} />
    </Routes></Suspense><Toasts />
  </BrowserRouter></MeContext.Provider>;
}

createRoot(document.getElementById("root")!).render(<App />);
