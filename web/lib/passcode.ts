import { createHash, timingSafeEqual } from "node:crypto";

export function matches(given: unknown, expected: string): boolean {
  if (typeof given !== "string") return false;
  const hash = (s: string) => createHash("sha256").update(s).digest();
  return timingSafeEqual(hash(given), hash(expected));
}
