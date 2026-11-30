import { useTheme } from "./hooks/useTheme";
import { AppShell } from "./shell/AppShell";
import { useActiveWorkspace } from "./state/useActiveWorkspace";
import { Button } from "./ui/Button";
import { Toaster } from "./ui/Toaster";

export default function App() {
  const { workspaceId, error, retry } = useActiveWorkspace();
  useTheme(); // applies a saved light/dark override on load

  return (
    <>
      {workspaceId ? (
        <AppShell />
      ) : (
        <main className="flex h-full items-center justify-center px-6" style={{ background: "var(--glow)" }}>
          {error && (
            <div role="alert" className="max-w-[440px] text-center">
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
