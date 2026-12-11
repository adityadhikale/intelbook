// The dev server compiles each page on its first request, which can take longer than a test
// waits. Ask for every page once first. The hint cookie only gets past the middleware; the
// pages themselves still need a real session to show anything.
const PAGES = ["/login", "/invite/warmup", "/reset/warmup", "/dashboard", "/admin/users"];

export default async function warmup() {
  const origin = `http://127.0.0.1:${process.env.IB_E2E_WEB_PORT ?? 3100}`;
  for (const page of PAGES) {
    await fetch(`${origin}${page}`, { headers: { cookie: "ib_session=1" }, redirect: "manual" });
  }
}
