import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

/** WCAG 2.1 A and AA, as far as a machine can check them (PLAN.md §19.7). */
export async function expectAccessible(page: Page, what: string) {
  // Dialogs and menus fade in; half-way through, their colours are not the real ones.
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished.catch(() => undefined))));
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const found = violations.flatMap((v) => v.nodes.map((n) => `${v.id}: ${n.target.join(" ")} | ${n.failureSummary}`));
  expect.soft(found, `${what}: accessibility`).toEqual([]);
}

/** Presses Tab until the control with this name has the focus, and checks that each stop on the
 * way can be seen to have it. */
export async function tabTo(page: Page, name: string | RegExp) {
  const target = page.locator(":focus").and(
    typeof name === "string"
      ? page.getByRole("button", { name, exact: true })
      : page.getByRole("tab", { name }).or(page.getByRole("button", { name })),
  );
  for (let stops = 0; stops < 120; stops++) {
    await page.keyboard.press("Tab");
    const unseen = await page.evaluate(async () => {
      const el = document.activeElement as HTMLElement | null;
      if (!el || el === document.body) return null;
      const look = async () => {
        await Promise.all(el.getAnimations().map((a) => a.finished.catch(() => undefined)));
        const s = getComputedStyle(el);
        return [s.outlineStyle, s.outlineWidth, s.outlineColor, s.boxShadow, s.borderColor, s.backgroundColor].join("|");
      };
      const focused = await look();
      el.blur();
      const plain = await look();
      el.focus({ preventScroll: true, focusVisible: true } as FocusOptions);
      return focused === plain ? el.outerHTML.slice(0, 200) : null;
    });
    expect.soft(unseen, "a control that does not show it has the focus").toBeNull();
    if (await target.count()) return;
  }
  throw new Error(`Tab never reached ${String(name)}`);
}
