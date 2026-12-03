import { lazy, useState, type ComponentProps, type ComponentType } from "react";
import { ChunkBoundary } from "./ChunkBoundary";

type Options = { message: string; reload?: boolean; className?: string; onError?: () => void; onRetry?: () => void };

/**
 * `React.lazy` with a failure path. A rejected lazy component stays rejected for good, so retrying needs a
 * fresh `lazy()`; this wraps one in a ChunkBoundary whose "Try again" makes it. Keep your own Suspense outside.
 * `reset()` swaps in a fresh lazy for callers that remount the component themselves.
 */
export function lazyRetry<P extends object>(factory: () => Promise<{ default: ComponentType<P> }>, options: Options) {
  let Inner = lazy(factory);
  const reset = () => {
    Inner = lazy(factory);
  };
  function Wrapper(props: P) {
    const [, bump] = useState(0);
    return (
      <ChunkBoundary
        {...options}
        onRetry={() => {
          reset();
          options.onRetry?.();
          bump((n) => n + 1);
        }}
      >
        <Inner {...(props as ComponentProps<typeof Inner>)} />
      </ChunkBoundary>
    );
  }
  return Object.assign(Wrapper, { reset });
}
