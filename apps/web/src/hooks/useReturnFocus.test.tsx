import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

function Page() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>Edit</button>
      <DropdownMenu>
        <DropdownMenuTrigger>More</DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuItem onSelect={() => setOpen(true)}>Rename</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogTitle>Edit it</DialogTitle>
          <DialogDescription>Test</DialogDescription>
        </DialogContent>
      </Dialog>
    </>
  );
}

async function closeWithEscape() {
  const dialog = await screen.findByRole("dialog");
  await waitFor(() => expect(dialog).toContainElement(document.activeElement as HTMLElement));
  fireEvent.keyDown(document.activeElement as Element, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
}

describe("a dialog that closes", () => {
  it("gives the focus back to the button that opened it", async () => {
    render(<Page />);
    const button = screen.getByRole("button", { name: "Edit" });
    button.focus();
    fireEvent.click(button);
    await closeWithEscape();
    await waitFor(() => expect(button).toHaveFocus());
  });

  it("gives it back to the menu button when a menu item opened it", async () => {
    render(<Page />);
    const menu = screen.getByRole("button", { name: "More" });
    menu.focus();
    fireEvent.keyDown(menu, { key: "Enter" });
    const item = await screen.findByRole("menuitem", { name: "Rename" });
    item.focus();
    fireEvent.click(item);
    await closeWithEscape();
    await waitFor(() => expect(menu).toHaveFocus());
  });
});
