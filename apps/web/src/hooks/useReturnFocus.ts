import { useRef } from "react";

type Handlers = { onOpenAutoFocus?: (event: Event) => void; onCloseAutoFocus?: (event: Event) => void };

/**
 * Gives the focus back to the control that opened a dialog when it closes. Radix does this only
 * for dialogs with a Trigger; ours are opened by state, and the keyboard's place was lost.
 */
export function useReturnFocus({ onOpenAutoFocus, onCloseAutoFocus }: Handlers) {
  const opener = useRef<HTMLElement | null>(null);
  return {
    onOpenAutoFocus: (event: Event) => {
      let active = document.activeElement;
      // An item of a menu goes away with the menu: come back to the button of the menu.
      const menu = active?.closest('[role="menu"]')?.getAttribute("aria-labelledby");
      if (menu) active = document.getElementById(menu);
      opener.current = active instanceof HTMLElement && active !== document.body ? active : null;
      onOpenAutoFocus?.(event);
    },
    onCloseAutoFocus: (event: Event) => {
      onCloseAutoFocus?.(event);
      if (event.defaultPrevented || !opener.current?.isConnected) return;
      event.preventDefault();
      opener.current.focus();
    },
  };
}
