import { useEffect, useReducer } from "react";
import Shell, { PAGES } from "./components/Shell";
import Home from "./pages/Home";
import Director from "./pages/Director";
import DataPage from "./pages/DataPage";
import Commitments from "./pages/Commitments";
import Ask from "./pages/Ask";
import MD from "./pages/MD";
import { useRoute } from "./store";
import { bootstrap, session } from "./api/live";

const VIEW = {
  home: () => <Home />,
  finance: () => <Director chair="finance" />,
  ops: () => <Director chair="ops" />,
  commercial: () => <Director chair="commercial" />,
  data: () => <DataPage />,
  md: () => <MD />,
  ask: () => <Ask />,
  log: () => <Commitments />,
};

function useSession() {
  const [, bump] = useReducer((x) => x + 1, 0);
  useEffect(() => { session.listeners.add(bump); return () => session.listeners.delete(bump); }, []);
  return session;
}

/* The screens read real records from the backend. Until they have arrived (or if they cannot), say so
   instead of showing numbers made up in the browser. */
function Gate() {
  const s = useSession();
  if (s.status === "error") {
    return (
      <div className="ax-decision"><div className="ax-tile" style={{ maxWidth: 640, margin: "48px auto" }}>
        <b>The data could not be loaded</b>
        <span>{s.error}</span>
        <small><button type="button" onClick={() => bootstrap()}>Try again</button></small>
      </div></div>
    );
  }
  if (s.status !== "ready") {
    return <div className="ax-decision"><div className="ax-tile" style={{ maxWidth: 640, margin: "48px auto" }}><b>Loading the business data…</b><span>First start can take up to a minute while the first data run completes.</span></div></div>;
  }
  return null;
}

export default function App() {
  const route = useRoute();
  const s = useSession();
  useEffect(() => { bootstrap(); }, []);
  const page = PAGES.find((p) => p.path === route) || PAGES[0];
  return <Shell page={page} key={page.id + s.status}>{s.status === "ready" ? VIEW[page.id]() : <Gate />}</Shell>;
}
