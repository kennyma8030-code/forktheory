import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App, { readParts } from "./App";
import { BRAND_NAME } from "./brand";
// Hanken Grotesk for everything, self-hosted so no font host is waited on, as
// one variable file for each script: names need the extended and Vietnamese
// letters, or "phở" is set half in a fallback.
import "@fontsource-variable/hanken-grotesk/wght.css";
import "./styles/tokens.css";
import "./styles/global.css";
import "./styles/ui.css";
import { opened } from "./lib/settings";
import { parseRoute } from "./state/route";
import { settingsNow } from "./state/settings";

document.title = BRAND_NAME;
// The theme is already on <html>, set by the script in index.html before the
// first paint; hooks/useTheme.ts keeps it there from here on.

// What this address opens on besides the list, without waiting for the first draw to find out.
readParts(opened(parseRoute(window.location.search), settingsNow()));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
