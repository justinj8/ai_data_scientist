import { lazy, type ComponentProps, type ComponentType } from "react";

/**
 * A component that loads on first use, and renders at once when its chunk is already in. `preload()` starts the
 * download early (on idle, or when the pointer reaches a tab); after that, rendering never suspends.
 *
 * That matters more than the download itself: whenever a Suspense fallback shows, React holds back the content
 * that replaces it until 300 ms after the fallback appeared, so even a chunk that arrives in 10 ms costs a third of
 * a second. `React.lazy` always suspends on its first render, even for a module that is already loaded.
 */
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- the same constraint React.lazy uses
export function preloadable<T extends ComponentType<any>>(factory: () => Promise<{ default: T }>) {
  let loaded: T | undefined;
  let pending: Promise<{ default: T }> | undefined;
  const load = () => {
    pending ??= factory().then(
      (m) => {
        loaded = m.default;
        return m;
      },
      (e) => {
        pending = undefined; // the next render or preload tries again
        throw e;
      },
    );
    return pending;
  };
  let Lazy = lazy(load);
  function Preloadable(props: ComponentProps<T>) {
    const Component = (loaded ?? Lazy) as ComponentType<ComponentProps<T>>;
    return <Component {...props} />;
  }
  return Object.assign(Preloadable, {
    preload: () => {
      load().catch(() => {}); // a failed preload is retried, and reported, when the component renders
    },
    /** Load the chunk now; resolves (or rejects) once it is in. */
    load: (): Promise<void> => load().then(() => undefined),
    isLoaded: () => loaded !== undefined,
    /** Forget a failed load, so the next render asks for the chunk again. */
    reset: () => {
      if (!loaded) Lazy = lazy(load);
    },
  });
}
