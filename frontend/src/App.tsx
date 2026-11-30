import { useTheme } from "./hooks/useTheme";
import { AppShell } from "./shell/AppShell";
import { useActiveWorkspace } from "./state/useActiveWorkspace";
import { Button } from "./ui/Button";

export default function App() {
  const { workspaceId, error } = useActiveWorkspace();
  useTheme(); // applies a saved light/dark override on load

  if (error && !workspaceId) {
    return (
      <main className="flex h-full items-center justify-center px-6" style={{ background: "var(--glow)" }}>
        <div role="alert" className="max-w-[440px] text-center">
          <h1 className="t-title">Can't reach the backend</h1>
          <p className="t-body mt-2 text-secondary">
            {error} Start it with <code className="font-mono text-[13px]">uv run adsci</code>, then reload this page.
          </p>
          <Button variant="primary" className="mt-5" onClick={() => window.location.reload()}>
            Reload
          </Button>
        </div>
      </main>
    );
  }
  if (!workspaceId) return <div className="h-full" style={{ background: "var(--glow)" }} />;
  return <AppShell />;
}
