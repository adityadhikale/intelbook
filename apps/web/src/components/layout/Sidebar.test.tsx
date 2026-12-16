import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ usePathname: () => "/clients" }));

import { Sidebar } from "@/components/layout/Sidebar";
import { useAuthStore } from "@/stores/authStore";

beforeEach(() => {
  window.localStorage.clear();
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role: "admin", mfaEnabled: true,
    sessionId: "s1", permissions: ["view_client_data", "manage_users"],
  });
});
afterEach(() => window.localStorage.clear());

describe("Sidebar", () => {
  it("collapses to icons, keeps the names for screen readers, and remembers it", () => {
    const { unmount } = render(<Sidebar onSignOut={() => {}} />);
    expect(screen.getByRole("link", { name: "Clients" })).toHaveAttribute("aria-current", "page");
    fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(screen.getByRole("link", { name: "Clients" })).toHaveAttribute("title", "Clients");
    expect(window.localStorage.getItem("intelbook.sidebar.collapsed")).toBe("1");
    unmount();

    render(<Sidebar onSignOut={() => {}} />);
    expect(screen.getByRole("button", { name: "Expand sidebar" })).toBeInTheDocument();
  });

  it("signs out from the foot of the sidebar", () => {
    const onSignOut = vi.fn();
    render(<Sidebar onSignOut={onSignOut} />);
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(onSignOut).toHaveBeenCalled();
    expect(screen.getByRole("link", { name: "Profile" })).toHaveAttribute("href", "/profile");
  });
});
