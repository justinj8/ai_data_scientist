import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { ProviderStatus } from "../../api/types";
import { THEME_KEY } from "../../hooks/useTheme";
import { SettingsDialog } from "./SettingsDialog";

vi.mock("../../api/client", () => ({
  api: {
    credentials: vi.fn(),
    getPreferences: vi.fn(),
    patchPreferences: vi.fn(),
    setApiKey: vi.fn(),
  },
}));

import { api } from "../../api/client";
const mocked = vi.mocked(api);

const RADIX = { timeout: 15_000 };

const status = (over: Partial<ProviderStatus> = {}): ProviderStatus => ({
  configured: false,
  has_api_key: false,
  has_subscription: false,
  from_env: false,
  subscription_supported: false,
  subscription_experimental: false,
  subscription_available: false,
  subscription_note: "Subscriptions are not available.",
  ...over,
});

let user: ReturnType<typeof userEvent.setup>;

beforeEach(() => {
  user = userEvent.setup();
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  mocked.credentials.mockResolvedValue({
    providers: { anthropic: status({ configured: true, has_api_key: true, masked: "sk-ant-…abcd" }), openai: status(), xai: status() },
  } as Awaited<ReturnType<typeof api.credentials>>);
  mocked.getPreferences.mockResolvedValue({ ai_briefing: true });
});
afterEach(() => vi.clearAllMocks());

function renderSettings() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <SettingsDialog open onClose={() => {}} />
    </QueryClientProvider>,
  );
  return screen.getByRole("dialog", { name: "Settings" });
}

test("AI briefing switch patches preferences", RADIX, async () => {
  mocked.patchPreferences.mockResolvedValue({ ai_briefing: false });
  const sheet = renderSettings();
  const sw = await within(sheet).findByRole("switch", { name: "Write briefing with AI" });
  await waitFor(() => expect(sw).toBeChecked());
  expect(within(sheet).getByText("Uses your selected model; numbers are always checked.")).toBeInTheDocument();
  await user.click(sw);
  await waitFor(() => expect(mocked.patchPreferences).toHaveBeenCalledWith({ ai_briefing: false }));
  await waitFor(() => expect(sw).not.toBeChecked());
});

test("a failed preference save reverts the switch and says why", RADIX, async () => {
  mocked.patchPreferences.mockRejectedValue(new Error("The backend is not reachable."));
  const sheet = renderSettings();
  const sw = await within(sheet).findByRole("switch", { name: "Write briefing with AI" });
  await waitFor(() => expect(sw).toBeChecked());
  await user.click(sw);
  expect(await within(sheet).findByRole("alert")).toHaveTextContent("Couldn't save the briefing setting. The backend is not reachable.");
  expect(sw).toBeChecked();
});

test("Appearance offers System, Light and Dark", RADIX, async () => {
  const sheet = renderSettings();
  const group = within(sheet).getByRole("radiogroup", { name: "Appearance" });
  expect(within(group).getByRole("radio", { name: "System" })).toBeChecked();
  await user.click(within(group).getByRole("radio", { name: "Dark" }));
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(localStorage.getItem(THEME_KEY)).toBe("dark");
  expect(within(group).getByRole("radio", { name: "Dark" })).toBeChecked();
});

test("provider cards show their status and save a key only to its provider", RADIX, async () => {
  mocked.setApiKey.mockResolvedValue(undefined as never);
  const sheet = renderSettings();
  expect(await within(sheet).findByText("Connected with API key sk-ant-…abcd")).toBeInTheDocument();
  await user.type(within(sheet).getByLabelText("OpenAI API key"), "sk-test");
  const card = within(sheet).getByRole("region", { name: /OpenAI/ });
  await user.click(within(card).getByRole("button", { name: "Save key" }));
  await waitFor(() => expect(mocked.setApiKey).toHaveBeenCalledWith("openai", "sk-test"));
});
