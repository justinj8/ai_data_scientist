import { useAppConfig } from "./api/publicMode";
import { useTheme } from "./hooks/useTheme";
import { AppShell } from "./shell/AppShell";
import { useActiveWorkspace } from "./state/useActiveWorkspace";
import { Button } from "./ui/Button";
import { Toaster } from "./ui/Toaster";

export default function App() {
  const { workspaceId, error: workspaceError, retry: retryWorkspace } = useActiveWorkspace();
  // Config loads alongside the workspace list. The shell waits for it so a public visitor never sees local-mode UI,
  // and a failed load is an error, not a silent fall back to local mode.
  const config = useAppConfig();
  const error = workspaceError ?? (config.isError ? config.error.message || "Could not reach the backend." : null);
  const retry = () => {
    if (config.isError) void config.refetch();
    retryWorkspace();
  };
  useTheme(); // applies a saved light/dark override on load

  return (
    <>
      {workspaceId && config.isSuccess ? (
        <AppShell />
      ) : (
        <main className="flex h-full items-center justify-center px-6">
          <div aria-hidden="true" className="scenery" />
          {error && (
            <div role="alert" className="glass max-w-[440px] rounded-[var(--r-pane)] px-8 py-7 text-center">
              <h1 className="t-title">Couldn't open a workspace</h1>
              <p className="t-body mt-2 text-secondary">{error}</p>
              <p className="t-callout mt-1 text-tertiary">
                If the backend isn't running, start it with <code className="font-mono text-[13px]">uv run adsci</code>.
              </p>
              <Button variant="primary" className="mt-5" onClick={retry}>
                Retry
              </Button>
            </div>
          )}
        </main>
      )}
      <Toaster />
    </>
  );
}
