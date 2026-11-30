import { ChatPanel } from "../../features/chat/ChatPanel";
import type { ViewProps } from "../views";
import { useWorkspaceModel } from "../workspaceQueries";

/** Stand-in until the streaming Ask view (Task 15): the v1 conversation, asking with the workspace's model. */
export default function AskPlaceholder({ wid, openSettings }: ViewProps) {
  const { model, setModel } = useWorkspaceModel(wid);
  return (
    <div className="-mb-16 flex h-[calc(100dvh-56px)] flex-col">
      <ChatPanel sessionId={wid} model={model} onOpenSettings={openSettings} onModelChange={setModel} />
    </div>
  );
}
