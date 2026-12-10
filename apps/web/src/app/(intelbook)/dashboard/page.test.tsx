import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import DashboardPage from "./page";

describe("DashboardPage", () => {
  it("renders the Firm Home heading", () => {
    render(<DashboardPage />);
    expect(screen.getByRole("heading", { name: "Firm Home" })).toBeInTheDocument();
  });
});
