import { X } from "lucide-react";
import { useState } from "react";
import { useIsPublic } from "../api/publicMode";

const DISMISSED = "adsci.publicNoticeDismissed";

function wasDismissed(): boolean {
  try {
    return sessionStorage.getItem(DISMISSED) === "1";
  } catch {
    return false;
  }
}

/** One slim line under the toolbar on the hosted demo; dismissing it lasts for this tab's session. */
export function PublicNotice() {
  const isPublic = useIsPublic();
  const [dismissed, setDismissed] = useState(wasDismissed);
  if (!isPublic || dismissed) return null;
  const dismiss = () => {
    try {
      sessionStorage.setItem(DISMISSED, "1");
    } catch {
      /* dismissed for now only */
    }
    setDismissed(true);
  };
  return (
    <div role="note" className="t-caption flex items-center gap-2 border-b-[0.5px] border-separator bg-fill px-4 py-1 text-secondary">
      <p className="min-w-0 flex-1">
        Apollo public demo. Files are deleted after 24 hours idle; don't upload anything sensitive. Your API key stays in this tab.
      </p>
      <button
        type="button"
        aria-label="Dismiss"
        onClick={dismiss}
        className="inline-flex size-5 shrink-0 items-center justify-center rounded-control text-tertiary transition-colors duration-150 hover:text-label"
      >
        <X size={12} strokeWidth={1.75} aria-hidden="true" />
      </button>
    </div>
  );
}
