import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

// Written by apps/api/tests/e2e_server.py when the test API starts.
export const STATE_DIR = path.join(__dirname, "..", ".state");

export interface SeededUser {
  email: string;
  password: string;
  fullName: string;
  totpSecret: string | null;
}

interface Seed {
  run: string;
  users: Record<"admin" | "viewer" | "analyst", SeededUser>;
}

export function seed(): Seed {
  return JSON.parse(readFileSync(path.join(STATE_DIR, "seed.json"), "utf-8")) as Seed;
}

interface Email {
  to: string;
  subject: string;
  text: string;
}

/** The newest emailed link of a kind ("invite" or "reset") sent to an address. */
export async function emailedLink(to: string, kind: "invite" | "reset"): Promise<string> {
  const outbox = path.join(STATE_DIR, "outbox");
  for (let tries = 0; tries < 50; tries++) {
    const emails = readdirSync(outbox)
      .sort()
      .reverse()
      .map((name) => JSON.parse(readFileSync(path.join(outbox, name), "utf-8")) as Email)
      .filter((email) => email.to === to);
    const match = emails[0]?.text.match(new RegExp(`/${kind}/([A-Za-z0-9_-]+)`));
    if (match) return `/${kind}/${match[1]}`;
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error(`no ${kind} email for ${to}`);
}
