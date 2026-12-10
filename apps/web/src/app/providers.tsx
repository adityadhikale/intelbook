"use client";

import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Toaster, toast } from "sonner";

import { toApiError } from "@/services/api";

/**
 * Server state lives in TanStack Query (PLAN.md §19.5). A failed request shows a toast with
 * the API's message, unless the query or mutation sets `meta: { silent: true }` because the
 * form shows the error inline (§19.3). A 401 is never toasted: the session handling has
 * already sent the user to the login page.
 */
function makeClient(): QueryClient {
  const report = (error: unknown, silent: unknown) => {
    const apiError = toApiError(error);
    if (silent === true || apiError.status === 401) return;
    toast.error(apiError.message);
  };
  return new QueryClient({
    queryCache: new QueryCache({ onError: (error, query) => report(error, query.meta?.silent) }),
    mutationCache: new MutationCache({
      onError: (error, _vars, _ctx, mutation) => report(error, mutation.meta?.silent),
    }),
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        retry: (failures, error) => {
          const status = toApiError(error).status;
          return status !== 0 && status < 500 ? false : failures < 2;
        },
        refetchOnWindowFocus: false,
      },
    },
  });
}

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(makeClient);
  return (
    <QueryClientProvider client={client}>
      {children}
      <Toaster position="top-right" richColors closeButton />
    </QueryClientProvider>
  );
}
