import GlassyDashboardDemo from "../components/demo";
import RagApp from "./App.jsx";

export default function Root() {
  const params = new URLSearchParams(window.location.search);
  const mode = params.get("app") ?? params.get("demo");

  if (mode === "rag") return <RagApp />;
  return <GlassyDashboardDemo />;
}
