import { Component, type ErrorInfo, type ReactNode } from "react";
import { Button } from "./Button";

type BoundaryProps = {
  children: ReactNode;
  message: string;
  reload?: boolean;
  className?: string;
  onError?: () => void;
  onRetry: () => void;
};

/** Catches a lazy chunk that failed to load (stale deploy hash, offline) and offers a calm way out. */
export class ChunkBoundary extends Component<BoundaryProps, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(this.props.message, error, info.componentStack);
    this.props.onError?.();
  }

  render() {
    if (!this.state.failed) return this.props.children;
    const { message, reload, className = "py-10", onRetry } = this.props;
    return (
      <div role="alert" className={`flex flex-wrap items-center gap-3 ${className}`}>
        <p className="t-callout text-secondary">{message}</p>
        <Button
          size="sm"
          onClick={() => {
            onRetry();
            this.setState({ failed: false });
          }}
        >
          Try again
        </Button>
        {reload && (
          <Button size="sm" variant="plain" onClick={() => window.location.reload()}>
            Reload
          </Button>
        )}
      </div>
    );
  }
}
