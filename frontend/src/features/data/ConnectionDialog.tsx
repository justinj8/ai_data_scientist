import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleX } from "lucide-react";
import { useEffect, useId, useMemo, useState } from "react";
import { api } from "../../api/client";
import { useHasSampleDatabase, useIsPublic } from "../../api/publicMode";
import type { Engine, SourceOut } from "../../api/types";
import { Button } from "../../ui/Button";
import { fieldClass, fieldLabelClass } from "../../ui/field";
import { Sheet } from "../../ui/Sheet";
import { buildConfig, ENGINES, type FieldSpec, SAMPLE_DB_NAME, suggestName } from "./connectionForm";

const ICON = { size: 16, strokeWidth: 1.75 } as const;
const checkboxClass = "size-4 shrink-0 accent-[var(--accent)]";

export interface ConnectionDialogProps {
  open: boolean;
  onClose: () => void;
  sessionId: string;
  /** Source names already in the workspace, so the suggested name doesn't collide. */
  taken?: string[];
  /** Reconnect this source instead: its name is fixed and only the password can change. */
  reconnect?: SourceOut | null;
}

/** Connect a database to a workspace, or reconnect one that became unavailable. */
export function ConnectionDialog({ open, onClose, sessionId, taken = [], reconnect = null }: ConnectionDialogProps) {
  const isPublic = useIsPublic();
  const [busy, setBusy] = useState(false);
  const close = () => {
    setBusy(false);
    onClose();
  };
  return (
    <Sheet
      open={open}
      onOpenChange={(o) => !o && !busy && close()}
      title={reconnect ? `Reconnect ${reconnect.name}` : "Connect a database"}
      description={
        reconnect
          ? isPublic
            ? "Enter the password again. The public demo never saves passwords."
            : "Enter the password if it changed, or leave it empty to try the saved settings again."
          : "Pick the database, fill in its details and test the connection before you connect."
      }
    >
      {/* The forms mount with the sheet, so each opening starts empty and nothing typed lingers. */}
      {reconnect ? (
        <ReconnectForm wid={sessionId} source={reconnect} onBusy={setBusy} onDone={close} />
      ) : (
        <ConnectForm wid={sessionId} taken={taken} onBusy={setBusy} onDone={close} />
      )}
    </Sheet>
  );
}

interface FormProps {
  wid: string;
  onBusy: (busy: boolean) => void;
  onDone: () => void;
}

/** On the public demo: no SQLite (a file on the server) and no raw URLs; hints say what happens to secrets. */
function publicHint(f: FieldSpec, isPublic: boolean): string | undefined {
  if (!isPublic) return f.hint;
  if (f.key === "host") return "Must be reachable from the internet.";
  if (f.key === "credentials_json") return "Read in your browser and used by this demo while it's awake. Never saved.";
  return f.hint;
}

function ConnectForm({ wid, taken, onBusy, onDone }: FormProps & { taken: string[] }) {
  const qc = useQueryClient();
  const uid = useId();
  const isPublic = useIsPublic();
  const hasSample = useHasSampleDatabase();
  const engines = isPublic ? ENGINES.filter((e) => e.engine !== "sqlite") : ENGINES;
  const [engine, setEngine] = useState<Engine>("postgresql");
  const [values, setValues] = useState<Record<string, string>>({});
  const [urlChosen, setUseUrl] = useState(false);
  const useUrl = urlChosen && !isPublic;
  const [name, setName] = useState("");
  const [test, setTest] = useState<{ ok: boolean; error: string | null } | null>(null);
  const spec = ENGINES.find((e) => e.engine === engine)!;
  const config = useMemo(() => buildConfig(engine, values, useUrl), [engine, values, useUrl]);
  const finalName = name || suggestName(engine, values, taken);

  const testMut = useMutation({ mutationFn: () => api.testConnection(config), onSuccess: setTest });
  const connect = useMutation({
    mutationFn: () => api.addConnection(wid, finalName, config),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["schema", wid] });
      onDone();
    },
  });
  const sample = useMutation({
    mutationFn: () => api.addSampleDatabase(wid),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["schema", wid] });
      onDone();
    },
  });
  const pending = connect.isPending || sample.isPending;
  useEffect(() => onBusy(pending), [pending, onBusy]);

  const set = (k: string, v: string) => {
    setValues((s) => ({ ...s, [k]: v }));
    setTest(null);
  };

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        connect.mutate();
      }}
      className="space-y-5 pt-2"
    >
      {hasSample && (
        <div className="rounded-control bg-fill px-3 py-3">
          <div className="flex items-center gap-3">
            <div className="min-w-0 flex-1">
              <p className="t-callout font-medium text-label">Sample database</p>
              <p className="t-caption text-secondary">Read-only PostgreSQL with retail orders, customers and an A/B test.</p>
            </div>
            {taken.includes(SAMPLE_DB_NAME) ? (
              <span className="t-callout flex items-center gap-1 text-secondary">
                <CircleCheck {...ICON} /> Connected
              </span>
            ) : (
              <Button onClick={() => sample.mutate()} disabled={pending}>
                {sample.isPending ? "Connecting…" : "Connect sample"}
              </Button>
            )}
          </div>
          {sample.error && (
            <p role="alert" className="t-callout mt-2 text-red">
              {sample.error.message}
            </p>
          )}
        </div>
      )}

      <fieldset>
        <legend className={fieldLabelClass}>{hasSample ? "Or connect your own" : "Database type"}</legend>
        <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-3">
          {engines.map((e) => (
            <button
              key={e.engine}
              type="button"
              onClick={() => {
                setEngine(e.engine);
                setTest(null);
              }}
              aria-pressed={engine === e.engine}
              className={`t-callout h-9 truncate rounded-control px-3 text-left transition-colors duration-150 ${
                engine === e.engine
                  ? "bg-[color-mix(in_srgb,var(--accent)_14%,transparent)] font-medium text-accent"
                  : "bg-fill text-label hover:bg-[color-mix(in_srgb,var(--label)_9%,transparent)]"
              }`}
            >
              {e.label}
            </button>
          ))}
        </div>
      </fieldset>

      {!isPublic && (
        <label className="t-callout flex items-center gap-2 text-secondary">
          <input type="checkbox" className={checkboxClass} checked={useUrl} onChange={(e) => setUseUrl(e.target.checked)} />
          Use a connection URL instead
        </label>
      )}

      {useUrl ? (
        <div>
          <label htmlFor={`${uid}-url`} className={fieldLabelClass}>
            Connection URL
          </label>
          <input
            id={`${uid}-url`}
            className={fieldClass}
            type="password"
            autoComplete="off"
            placeholder={spec.urlExample}
            value={values.url ?? ""}
            onChange={(e) => set("url", e.target.value)}
          />
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {spec.fields.map((field) => {
            const f = { ...field, hint: publicHint(field, isPublic) };
            const id = `${uid}-${f.key}`;
            const wide = f.type === "file" || (f.key === "database" && engine === "sqlite");
            if (f.type === "checkbox") {
              return (
                <label key={f.key} className="t-callout flex items-center gap-2 self-end pb-2 text-label">
                  <input
                    type="checkbox"
                    className={checkboxClass}
                    checked={values[f.key] === "true"}
                    onChange={(e) => set(f.key, String(e.target.checked))}
                  />
                  {f.label}
                </label>
              );
            }
            return (
              <div key={f.key} className={wide ? "sm:col-span-2" : undefined}>
                <label htmlFor={id} className={fieldLabelClass}>
                  {f.label}
                </label>
                {f.type === "file" ? (
                  <input
                    id={id}
                    type="file"
                    accept="application/json,.json"
                    aria-describedby={f.hint ? `${id}-hint` : undefined}
                    className="t-callout block w-full text-secondary file:mr-3 file:rounded-full file:border-0 file:bg-fill file:px-3 file:py-1 file:text-label"
                    onChange={async (e) => {
                      const file = e.target.files?.[0];
                      if (file) set(f.key, await file.text());
                    }}
                  />
                ) : (
                  <input
                    id={id}
                    className={fieldClass}
                    type={f.type === "password" ? "password" : f.type === "number" ? "number" : "text"}
                    autoComplete="off"
                    aria-describedby={f.hint ? `${id}-hint` : undefined}
                    placeholder={f.placeholder ?? (f.key === "port" && spec.defaultPort ? String(spec.defaultPort) : undefined)}
                    value={values[f.key] ?? ""}
                    onChange={(e) => set(f.key, e.target.value)}
                  />
                )}
                {f.hint && (
                  <p id={`${id}-hint`} className="t-caption mt-1 text-tertiary">
                    {f.hint}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}

      <div>
        <label htmlFor={`${uid}-name`} className={fieldLabelClass}>
          Name in this workspace
        </label>
        <input
          id={`${uid}-name`}
          className={fieldClass}
          value={name}
          placeholder={finalName}
          aria-describedby={`${uid}-name-hint`}
          onChange={(e) => setName(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_"))}
        />
        <p id={`${uid}-name-hint`} className="t-caption mt-1 text-tertiary">
          {isPublic
            ? "The assistant refers to this source by name. Your password is used while the demo is awake and never saved."
            : "The assistant refers to this source by name. Saved encrypted on this machine so the workspace can reconnect."}
        </p>
      </div>

      {test && (
        <p role="status" className={`t-callout flex items-start gap-1.5 ${test.ok ? "text-green" : "text-red"}`}>
          {test.ok ? <CircleCheck {...ICON} className="mt-px shrink-0" /> : <CircleX {...ICON} className="mt-px shrink-0" />}
          {test.ok ? "Connection works." : test.error}
        </p>
      )}
      {testMut.error && (
        <p role="alert" className="t-callout text-red">
          Couldn't test the connection. {testMut.error.message}
        </p>
      )}
      {connect.error && (
        <p role="alert" className="t-callout text-red">
          {connect.error.message}
        </p>
      )}

      <div className="flex justify-end gap-2 border-t-[0.5px] border-separator pt-4">
        <Button onClick={() => testMut.mutate()} disabled={testMut.isPending || pending}>
          {testMut.isPending ? "Testing…" : "Test connection"}
        </Button>
        <Button type="submit" variant="primary" disabled={pending}>
          {connect.isPending ? "Connecting…" : "Connect"}
        </Button>
      </div>
    </form>
  );
}

function ReconnectForm({ wid, source, onBusy, onDone }: FormProps & { source: SourceOut }) {
  const qc = useQueryClient();
  const uid = useId();
  const [password, setPassword] = useState("");
  const reconnect = useMutation({
    mutationFn: () => api.reconnectSource(wid, source.name, password || undefined),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["schema", wid] });
      onDone();
    },
  });
  useEffect(() => onBusy(reconnect.isPending), [reconnect.isPending, onBusy]);

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        reconnect.mutate();
      }}
      className="space-y-4 pt-2"
    >
      {source.error && <p className="t-callout rounded-control bg-fill px-3 py-2 text-secondary">{source.error}</p>}
      <div>
        <label htmlFor={`${uid}-name`} className={fieldLabelClass}>
          Name
        </label>
        <input id={`${uid}-name`} className={fieldClass} value={source.name} readOnly />
      </div>
      <div>
        <label htmlFor={`${uid}-password`} className={fieldLabelClass}>
          Password
        </label>
        <input
          id={`${uid}-password`}
          type="password"
          autoComplete="off"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className={fieldClass}
        />
      </div>
      {reconnect.error && (
        <p role="alert" className="t-callout text-red">
          {reconnect.error.message}
        </p>
      )}
      <div className="flex justify-end gap-2 pt-1">
        <Button onClick={onDone} disabled={reconnect.isPending}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" disabled={reconnect.isPending}>
          {reconnect.isPending ? "Reconnecting…" : "Reconnect"}
        </Button>
      </div>
    </form>
  );
}
