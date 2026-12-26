import { ReactNode, useState } from "react";
import { Field, Page } from "../ui";

const useNum = (start: number) => { const [v, set] = useState(String(start)); return [Math.max(0, +v || 0), { type: "number", min: 0, step: "any", inputMode: "decimal" as const, value: v, onChange: (e: any) => set(e.target.value) }] as const; };
const n = (v: number, d = 1) => (isFinite(v) ? v.toLocaleString(undefined, { maximumFractionDigits: d }) : "–");
const Calc = ({ title, children, out, how }: { title: string; children: ReactNode; out: ReactNode; how: ReactNode }) => <section className="calc"><h2>{title}</h2><div className="calc-in">{children}</div><div className="calc-out" aria-live="polite">{out}</div><p className="muted">{how}</p></section>;
const EPA = "https://www.epa.gov/ground-water-and-drinking-water/emergency-disinfection-drinking-water";

export default function Calculators() {
  return <Page title="Calculators"><Water /><Bleach /><Power /><Fuel /></Page>;
}
function Water() {
  const [people, p] = useNum(4), [days, d] = useNum(14);
  const gal = people * days;
  return <Calc title="Water to store" out={<><b>{n(gal)} gallons</b> <span>{n(gal * 3.785)} litres, about {n(Math.ceil(gal / 55), 0)} 55-gallon drums</span></>} how={<>People × days × 1 gallon. One gallon per person per day for drinking and sanitation is the Ready.gov minimum; needs can double in very hot weather. Source: ready.gov/water</>}>
    <Field label="People"><input {...p} /></Field><Field label="Days"><input {...d} /></Field></Calc>;
}
function Bleach() {
  const [amount, a] = useNum(5), [unit, setUnit] = useState("gal"), [strength, setStrength] = useState("8.25"), [cloudy, setCloudy] = useState(false);
  const gal = unit === "gal" ? amount : amount / 3.785, twice = cloudy ? 2 : 1;
  const drops = gal * (strength === "6" ? 8 : 6) * twice, tsp = gal * (strength === "6" ? 1 / 12 : 1 / 16) * twice;
  return <Calc title="Bleach to disinfect water" out={<>{gal <= 2 ? <b>{n(Math.ceil(drops), 0)} drops</b> : <><b>{n(tsp, 2)} teaspoons</b> <span>{n(tsp * 4.93)} mL</span></>}<p>Stir and wait 30 minutes. The water should smell slightly of chlorine; if it doesn't, repeat the dose and wait 15 more minutes. This does not remove heavy metals, salts or most other chemicals.</p></>}
    how={<>EPA table: per gallon, 8 drops of 6% or 6 drops of 8.25% bleach; for 8 gallons, 2/3 or 1/2 teaspoon. Doubled for cloudy, colored or very cold water. Source: <span className="break">{EPA}</span></>}>
    <Field label="Water"><input {...a} /></Field><Field label="Unit"><select value={unit} onChange={(e) => setUnit(e.target.value)}><option value="gal">US gallons</option><option value="l">Litres</option></select></Field>
    <Field label="Bleach strength on the label" hint="Plain, unscented bleach only. For any other strength, don't use this calculator."><select value={strength} onChange={(e) => setStrength(e.target.value)}><option value="8.25">8.25%</option><option value="6">6%</option></select></Field>
    <label className="check"><input type="checkbox" checked={cloudy} onChange={(e) => setCloudy(e.target.checked)} /> Cloudy, colored or very cold</label></Calc>;
}
function Power() {
  const [wh, w] = useNum(1200), [days, d] = useNum(2), [sun, s] = useNum(4), [volts, setVolts] = useState("12"), [depth, setDepth] = useState("0.8");
  const battery = (wh * days) / (+depth * 0.9), panel = wh / (sun * 0.75);
  return <Calc title="Solar and battery size" out={<><b>{n(battery, 0)} Wh of battery</b> <span>{n(battery / +volts, 0)} Ah at {volts} V</span><br /><b>{n(panel, 0)} W of panels</b></>} how="Battery = daily use × days without sun ÷ (usable share × 90% inverter efficiency). Panels = daily use ÷ (sun hours × 75% system efficiency). These are planning estimates using common derating figures.">
    <Field label="Daily use (watt-hours)" hint="Watts × hours, added up for each device."><input {...w} /></Field><Field label="Days without sun"><input {...d} /></Field><Field label="Full-sun hours a day"><input {...s} /></Field>
    <Field label="Battery type"><select value={depth} onChange={(e) => setDepth(e.target.value)}><option value="0.8">Lithium iron phosphate (80% usable)</option><option value="0.5">Lead-acid (50% usable)</option></select></Field><Field label="Voltage"><select value={volts} onChange={(e) => setVolts(e.target.value)}><option>12</option><option>24</option><option>48</option></select></Field></Calc>;
}
function Fuel() {
  const [rate, r] = useNum(0.5), [hours, h] = useNum(8), [days, d] = useNum(7);
  return <Calc title="Generator fuel" out={<><b>{n(rate * hours * days)} gallons</b> <span>{n(rate * hours)} a day</span></>} how="Gallons per hour × hours a day × days. Take the burn rate from the generator's manual at the load you expect. Run it outdoors, at least 20 feet from windows, doors and attached garages (ready.gov/power-outages).">
    <Field label="Gallons per hour"><input {...r} /></Field><Field label="Hours a day"><input {...h} /></Field><Field label="Days"><input {...d} /></Field></Calc>;
}
