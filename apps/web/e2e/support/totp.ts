import { createHmac } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

import { STATE_DIR } from "./state";

// RFC 6238 codes (SHA-1, 6 digits, 30 s), as an authenticator app shows them.
const STEP_SECONDS = 30;
const BASE32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

function base32Decode(text: string): Buffer {
  const clean = text.replace(/[\s=]/g, "").toUpperCase();
  let bits = 0;
  let value = 0;
  const out: number[] = [];
  for (const char of clean) {
    const index = BASE32.indexOf(char);
    if (index < 0) throw new Error(`not base32: ${char}`);
    value = (value << 5) | index;
    bits += 5;
    if (bits >= 8) {
      out.push((value >>> (bits - 8)) & 0xff);
      bits -= 8;
    }
  }
  return Buffer.from(out);
}

export function codeAt(secret: string, step: number): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const hmac = createHmac("sha1", base32Decode(secret)).update(counter).digest();
  const offset = hmac[hmac.length - 1] & 0x0f;
  const number = (hmac.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return number.toString().padStart(6, "0");
}

// The API accepts the current step and one either side, each only once per user. The steps
// used are kept on disk: Playwright starts a new worker after a failed test.
const USED_FILE = path.join(STATE_DIR, "totp-used.json");

function readUsed(): Record<string, number> {
  return existsSync(USED_FILE) ? (JSON.parse(readFileSync(USED_FILE, "utf-8")) as Record<string, number>) : {};
}

/** A code the API has not seen yet for this secret; waits for the next step if needed. */
export async function freshCode(secret: string): Promise<string> {
  for (;;) {
    const current = Math.floor(Date.now() / 1000 / STEP_SECONDS);
    const usedSteps = readUsed();
    const used = usedSteps[secret] ?? -Infinity;
    const step = used < current ? current : used + 1;
    if (step <= current + 1) {
      writeFileSync(USED_FILE, JSON.stringify({ ...usedSteps, [secret]: step }));
      return codeAt(secret, step);
    }
    await new Promise((resolve) => setTimeout(resolve, 1_000));
  }
}
