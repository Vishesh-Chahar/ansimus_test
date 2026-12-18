import { useEffect, useState } from "react";
import { loadDrivers, session } from "../api/live";
import { Md } from "./Text";
import { num, signed } from "../api/text";

/* What the backend finds behind a metric, for the belief in the room. Renders nothing if the API has no answer. */
export default function Drivers({ metric, belief }) {
  const [d, setD] = useState(null);
  useEffect(() => { let on = true; loadDrivers(metric, belief).then((r) => on && setD(r)); return () => { on = false; }; }, [metric, belief, session.online]);
  if (!d) return null;
  return (
    <div className="ax-drv"><small>What the backend finds behind it</small>
      {d.verdict && <p style={{ margin: "0 0 6px" }}><Md text={d.verdict} /></p>}
      {d.rows.length > 0 && <ul>{d.rows.slice(0, 6).map((r, i) => (
        <li key={i}><span>{r.name}{r.share != null && <small>{num(r.share * 100, 0)}% of the change</small>}</span><b>{typeof r.value === "number" ? signed(r.value, 2) + (r.pts ? " pts" : "") : r.value}</b></li>))}</ul>}
    </div>
  );
}
