import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { WorkspaceStoreProvider } from "./state/workspaces";
import "@fontsource-variable/instrument-sans/standard.css";
import "./index.css";

const queryClient = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false, retry: 1 } } });

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <WorkspaceStoreProvider>
        <App />
      </WorkspaceStoreProvider>
    </QueryClientProvider>
  </StrictMode>,
);
