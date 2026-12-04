import * as Select from "@radix-ui/react-select";
import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown } from "lucide-react";
import { api } from "../../api/client";
import { useIsPublic } from "../../api/publicMode";
import { useModelChoices } from "../../shell/workspaceQueries";

const ITEM =
  "relative flex cursor-default select-none items-center gap-2 rounded-control py-1.5 pr-3 pl-7 outline-none data-[disabled]:opacity-40 data-[highlighted]:bg-accent data-[highlighted]:text-white [&[data-highlighted]_.detail]:text-white/75";

function Item({ value, label, detail, disabled }: { value: string; label: string; detail?: string; disabled?: boolean }) {
  return (
    <Select.Item value={value} disabled={disabled} className={ITEM}>
      <Select.ItemIndicator className="absolute left-2 inline-flex">
        <Check size={14} strokeWidth={2} />
      </Select.ItemIndicator>
      <Select.ItemText>{label}</Select.ItemText>
      {detail && <span className="detail ml-auto pl-4 text-[12px] text-tertiary">{detail}</span>}
    </Select.Item>
  );
}

/** Choose the model: the four latest-model choices, plus every tool-capable model from connected providers. */
export function ModelPicker({
  value,
  onChange,
  onOpenSettings,
}: {
  value: string;
  onChange: (v: string) => void;
  onOpenSettings: () => void;
}) {
  const isPublic = useIsPublic();
  const { choices, isFetched } = useModelChoices();
  const all = useQuery({ queryKey: ["models-all"], queryFn: api.allModels, staleTime: 60_000, enabled: !isPublic });
  const others = all.data?.models ?? [];
  const known = choices.some((c) => c.key === value) || others.some((m) => m.id === value);
  // On the public demo there are no choices until the visitor adds a key.
  const noKey = isPublic && isFetched && choices.length === 0;
  const noneAvailable = isPublic ? noKey : choices.length > 0 && !choices.some((c) => c.available);

  return (
    <div className="flex items-center gap-2">
      {noneAvailable && (
        <button type="button" onClick={onOpenSettings} className="text-[13px] font-medium text-accent">
          Add a model
        </button>
      )}
      <Select.Root value={noKey ? "" : value} onValueChange={onChange}>
        <Select.Trigger
          aria-label="Model"
          className="inline-flex h-7 max-w-[15rem] items-center max-[560px]:max-w-[6.5rem] gap-1 rounded-control px-2 text-[13px] text-secondary outline-none focus-visible:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_30%,transparent)] transition-colors duration-150 hover:bg-fill hover:text-label data-[state=open]:bg-fill data-[state=open]:text-label"
        >
          <span className="truncate">
            <Select.Value placeholder="Choose a model" />
          </span>
          <Select.Icon className="shrink-0">
            <ChevronDown size={14} strokeWidth={1.75} />
          </Select.Icon>
        </Select.Trigger>
        <Select.Portal>
          <Select.Content
            position="popper"
            align="end"
            sideOffset={6}
            className="material hairline shadow-float z-50 max-h-[min(420px,var(--radix-select-content-available-height))] min-w-[240px] overflow-hidden rounded-card text-[13px] text-label"
            style={{ animation: "ui-pop-in 120ms ease-out" }}
          >
            <Select.Viewport className="p-1">
              {choices.map((c) => (
                <Item
                  key={c.key}
                  value={c.key}
                  label={c.label}
                  disabled={!c.available}
                  detail={c.available ? (c.billed_to && c.billed_to !== "api_key" ? "Plan" : c.model.id) : "Needs credentials"}
                />
              ))}
              {others.length > 0 && (
                <Select.Group>
                  <Select.Label className="px-7 pt-2 pb-1 text-[11px] font-semibold text-tertiary">Other models</Select.Label>
                  {others.map((m) => (
                    <Item key={m.id} value={m.id} label={m.display_name} detail={m.display_name === m.id ? undefined : m.id} />
                  ))}
                </Select.Group>
              )}
              {!known && !noKey && <Item value={value} label={value} />}
            </Select.Viewport>
          </Select.Content>
        </Select.Portal>
      </Select.Root>
    </div>
  );
}
