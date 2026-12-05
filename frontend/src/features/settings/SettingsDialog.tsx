import * as Switch from "@radix-ui/react-switch";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, type ReactNode } from "react";
import { api } from "../../api/client";
import { useIsPublic, useModelKey, type StoredModelKey } from "../../api/publicMode";
import type { Preferences, Provider, ProviderStatus } from "../../api/types";
import { useTheme, type Theme } from "../../hooks/useTheme";
import { Sheet } from "../../ui/Sheet";
import { ProviderCard } from "./ProviderCard";

const ORDER: Provider[] = ["anthropic", "openai", "xai"];
const THEMES: { value: Theme; label: string }[] = [
  { value: "system", label: "System" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
];
const PREFS_KEY = ["preferences"];

/** What a provider card shows on the public demo, where the only credential is the key held in this tab. */
function publicStatus(provider: Provider, own: StoredModelKey | null): ProviderStatus {
  const mine = own?.provider === provider;
  return {
    configured: mine,
    has_api_key: mine,
    masked: mine ? `…${own.key.slice(-4)}` : null,
    has_subscription: false,
    from_env: false,
    subscription_supported: false,
    subscription_experimental: false,
    subscription_available: false,
    subscription_note: "",
  };
}

/** Settings: appearance, how the briefing is written, and the model providers' credentials. */
export function SettingsDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const isPublic = useIsPublic();
  const own = useModelKey();
  const creds = useQuery({ queryKey: ["credentials"], queryFn: api.credentials, enabled: open && !isPublic });
  return (
    <Sheet open={open} onOpenChange={(o) => !o && onClose()} title="Settings">
      <div className="space-y-7 pt-2">
        <Section title="Appearance">
          <AppearancePicker />
        </Section>

        {!isPublic && (
          <Section title="Briefing">
            <BriefingSwitch enabled={open} />
          </Section>
        )}

        <Section title="Models and credentials">
          <p className="t-callout mb-3 max-w-[62ch] text-secondary">
            {isPublic
              ? "Ask runs on your own API key. It stays in this tab, is sent only with your questions, and is gone when you close the tab."
              : "Connect at least one provider. Keys and sign-ins are stored encrypted on this machine and sent only to their own provider. The model picker uses the newest Opus, Sonnet, GPT and Grok models your credentials can reach."}
          </p>
          {creds.error && (
            <p role="alert" className="t-callout mb-3 text-red">
              Couldn't load your credentials. {creds.error.message}
            </p>
          )}
          <div className="space-y-3">
            {isPublic
              ? ORDER.map((p) => <ProviderCard key={p} provider={p} status={publicStatus(p, own)} />)
              : creds.data && ORDER.map((p) => <ProviderCard key={p} provider={p} status={creds.data.providers[p]} />)}
          </div>
        </Section>
      </div>
    </Sheet>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id}>
      <h3 id={id} className="t-callout mb-2 font-semibold text-label">
        {title}
      </h3>
      {children}
    </section>
  );
}

function AppearancePicker() {
  const { theme, setTheme } = useTheme();
  const name = useId();
  return (
    <div role="radiogroup" aria-label="Appearance" className="inline-flex rounded-full bg-fill p-0.5">
      {THEMES.map((t) => (
        <label key={t.value} className="relative">
          <input
            type="radio"
            name={name}
            value={t.value}
            checked={theme === t.value}
            onChange={() => setTheme(t.value)}
            className="peer sr-only"
          />
          <span className="t-callout block cursor-default rounded-full px-4 py-1 text-secondary transition-colors duration-150 select-none hover:text-label peer-checked:bg-surface peer-checked:font-medium peer-checked:text-label peer-checked:shadow-card peer-focus-visible:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)]">
            {t.label}
          </span>
        </label>
      ))}
    </div>
  );
}

function BriefingSwitch({ enabled }: { enabled: boolean }) {
  const qc = useQueryClient();
  const id = useId();
  const prefs = useQuery({ queryKey: PREFS_KEY, queryFn: api.getPreferences, enabled });
  const save = useMutation({
    mutationFn: (patch: Partial<Preferences>) => api.patchPreferences(patch),
    // Flip at once; put the old value back if the save fails.
    onMutate: async (patch) => {
      await qc.cancelQueries({ queryKey: PREFS_KEY });
      const previous = qc.getQueryData<Preferences>(PREFS_KEY);
      if (previous) qc.setQueryData<Preferences>(PREFS_KEY, { ...previous, ...patch });
      return { previous };
    },
    onError: (_e, _patch, ctx) => {
      if (ctx?.previous) qc.setQueryData(PREFS_KEY, ctx.previous);
    },
    onSuccess: (next) => qc.setQueryData(PREFS_KEY, next),
  });

  return (
    <div className="rounded-card bg-surface px-4 py-3 hairline">
      <div className="flex items-center justify-between gap-4">
        <div className="min-w-0">
          <label htmlFor={id} className="t-body block text-label">
            Write briefing with AI
          </label>
          <p id={`${id}-hint`} className="t-caption text-secondary">
            Uses your selected model; numbers are always checked.
          </p>
        </div>
        <Switch.Root
          id={id}
          aria-describedby={`${id}-hint`}
          checked={prefs.data?.ai_briefing ?? false}
          disabled={!prefs.data || save.isPending}
          onCheckedChange={(checked) => save.mutate({ ai_briefing: checked })}
          className="relative inline-flex h-[22px] w-[38px] shrink-0 items-center rounded-full bg-[color-mix(in_srgb,var(--label)_16%,transparent)] transition-colors duration-150 outline-none focus-visible:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)] disabled:opacity-50 data-[state=checked]:bg-green-fill"
        >
          <Switch.Thumb className="block h-[18px] w-[18px] translate-x-[2px] rounded-full bg-white shadow-[0_1px_3px_rgba(0,0,0,0.25)] transition-transform duration-150 data-[state=checked]:translate-x-[18px] motion-reduce:transition-none" />
        </Switch.Root>
      </div>
      {prefs.error && (
        <p role="alert" className="t-callout mt-2 text-red">
          Couldn't load your preferences. {prefs.error.message}
        </p>
      )}
      {save.error && (
        <p role="alert" className="t-callout mt-2 text-red">
          Couldn't save the briefing setting. {save.error.message}
        </p>
      )}
    </div>
  );
}
