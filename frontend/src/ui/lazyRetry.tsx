import { useState, type ComponentType } from "react";
import { ChunkBoundary } from "./ChunkBoundary";
import { preloadable } from "./preloadable";

type Options = { message: string; reload?: boolean; className?: string; onError?: () => void; onRetry?: () => void };

/**
 * `preloadable` with a failure path. A rejected lazy component stays rejected for good, so retrying needs a
 * fresh `lazy()`; this wraps one in a ChunkBoundary whose "Try again" makes it. Keep your own Suspense outside.
 * `reset()` swaps in a fresh lazy for callers that remount the component themselves.
 */
export function lazyRetry<P extends object>(factory: () => Promise<{ default: ComponentType<P> }>, options: Options) {
  const Inner = preloadable(factory);
  function Wrapper(props: P) {
    const [, bump] = useState(0);
    return (
      <ChunkBoundary
        {...options}
        onRetry={() => {
          Inner.reset();
          options.onRetry?.();
          bump((n) => n + 1);
        }}
      >
        <Inner {...props} />
      </ChunkBoundary>
    );
  }
  return Object.assign(Wrapper, { reset: Inner.reset, preload: Inner.preload, load: Inner.load, isLoaded: Inner.isLoaded });
}
