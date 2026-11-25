import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { createI18n } from "cliver-playbook-app-basic";
import { ragTranslations } from "cliver-playbook-app-rag";
import { installAuthClient, userTranslations } from "cliver-playbook-app-user";

import App from "@/App";
import { projectTranslations } from "@/i18n";
import "@/styles/index.css";

// Axios interceptors are global: install before the first request.
// i18next must be initialised before the first component renders.
installAuthClient();
createI18n(userTranslations, ragTranslations, projectTranslations);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
