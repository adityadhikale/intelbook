// What other pages show from holdings, views and limits: asked again after a change to any of them.
import type { QueryClient } from "@tanstack/react-query";

const SHOWN = [/\/consolidated$/, /\/firm\/concentration$/, /\/instruments\/[^/]+\/holders$/, /\/views\/firm$/, /\/clients\/[^/]+\/views$/,
  /\/plans-vs-actual$/, /\/vs-actual$/];

export function refreshViewsAndConcentration(queryClient: QueryClient): Promise<void> {
  return queryClient.invalidateQueries({ predicate: (q) => SHOWN.some((path) => path.test(String(q.queryKey[0]))) });
}
