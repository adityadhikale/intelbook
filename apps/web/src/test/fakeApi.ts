// A fake API for component tests: answers requests made through `api` (and the generated
// hooks) without a network. Register handlers by "METHOD /path" (path after the API prefix).
import type { AxiosAdapter, InternalAxiosRequestConfig } from "axios";

import { API_PREFIX, api } from "@/services/api";

export type Handler = (config: InternalAxiosRequestConfig) => [number, unknown];

export interface FakeApi {
  calls: { method: string; path: string; body: unknown; auth: string | undefined }[];
  on: (route: string, handler: Handler | [number, unknown]) => void;
  restore: () => void;
}

export function ok<T>(data: T, message = "OK") {
  return { isSuccess: true, message, data };
}

export function fail(message: string, code?: string) {
  return { isSuccess: false, message, data: null, errors: code ? [{ code }] : [] };
}

export function fakeApi(): FakeApi {
  const original = api.defaults.adapter;
  const handlers = new Map<string, Handler>();
  const calls: FakeApi["calls"] = [];

  const adapter: AxiosAdapter = async (config) => {
    const method = (config.method ?? "get").toUpperCase();
    const path = (config.url ?? "").replace(API_PREFIX, "");
    const body = typeof config.data === "string" ? JSON.parse(config.data) : config.data;
    const auth = config.headers?.get?.("Authorization") as string | undefined;
    calls.push({ method, path, body, auth });
    const handler = handlers.get(`${method} ${path}`);
    const [status, data] = handler ? handler(config) : [404, fail("Not found")];
    const response = { data, status, statusText: String(status), headers: {}, config, request: {} };
    if (status >= 400) {
      const { AxiosError } = await import("axios");
      throw new AxiosError(`HTTP ${status}`, String(status), config, {}, response);
    }
    return response;
  };
  api.defaults.adapter = adapter;

  return {
    calls,
    on: (route, handler) => handlers.set(route, Array.isArray(handler) ? () => handler : handler),
    restore: () => {
      api.defaults.adapter = original;
    },
  };
}
