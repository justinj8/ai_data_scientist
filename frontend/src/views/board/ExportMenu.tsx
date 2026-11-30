import { FileCode2, FileText, Share } from "lucide-react";
import { api } from "../../api/client";
import { Button } from "../../ui/Button";
import { Menu } from "../../ui/Menu";

const ICON = { size: 16, strokeWidth: 1.75 } as const;

/** Downloads the workspace as a Jupyter notebook or a Markdown report. */
export function ExportMenu({ wid }: { wid: string }) {
  return (
    <Menu
      items={[
        {
          label: "Notebook (.ipynb)",
          href: api.exportUrl(wid, "notebook"),
          download: true,
          icon: <FileCode2 {...ICON} aria-hidden="true" />,
        },
        {
          label: "Report (.md)",
          href: api.exportUrl(wid, "report"),
          download: true,
          icon: <FileText {...ICON} aria-hidden="true" />,
        },
      ]}
    >
      <Button size="sm">
        <Share size={14} strokeWidth={1.75} aria-hidden="true" />
        Export
      </Button>
    </Menu>
  );
}
