import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import Root from "./Root";
import "./index.css";
import "./styles.css";

createRoot(document.getElementById("react-root")!).render(
  <StrictMode>
    <Root />
  </StrictMode>,
);
