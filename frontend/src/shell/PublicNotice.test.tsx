import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";

vi.mock("../api/client", () => ({ api: { getConfig: vi.fn() } }));

import { api } from "../api/client";
import { PublicNotice } from "./PublicNotice";

const mocked = vi.mocked(api);
const COPY = "Apollo public demo. Files are deleted after 24 hours idle; don't upload anything sensitive. Your API key stays in this tab.";

function renderNotice() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <PublicNotice />
    </QueryClientProvider>,
  );
}

beforeEach(() => sessionStorage.clear());

test("public notice shows, dismisses and stays dismissed for the session", async () => {
  mocked.getConfig.mockResolvedValue({ public: true });
  const first = renderNotice();
  expect(await screen.findByText(COPY)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(screen.queryByText(COPY)).not.toBeInTheDocument();
  first.unmount();

  renderNotice();
  await vi.waitFor(() => expect(mocked.getConfig).toHaveBeenCalledTimes(2));
  expect(screen.queryByText(COPY)).not.toBeInTheDocument();
});

test("the notice is absent in local mode", async () => {
  mocked.getConfig.mockResolvedValue({ public: false });
  renderNotice();
  await vi.waitFor(() => expect(mocked.getConfig).toHaveBeenCalled());
  expect(screen.queryByText(COPY)).not.toBeInTheDocument();
});
