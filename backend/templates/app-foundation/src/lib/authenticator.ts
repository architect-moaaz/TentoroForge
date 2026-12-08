/**
 * AN AUTHENTICATOR APP — the second step a role's sign-in rule may ask for
 * (`signIn.roleRules[].authenticator`, `lib/sign-in-rules.ts`).
 *
 *   - TOTP as RFC 6238 says it: HMAC-SHA1 over the 30-second step, six digits,
 *     one step either side allowed for a clock that drifts. A code once used
 *     is not taken again (`authenticatorLastStep`), so one read over a
 *     shoulder opens nothing twice.
 *   - The shared secret is SEALED at rest with the app's own key
 *     (`lib/sensitive-crypto.ts`, SENSITIVE_ENCRYPTION_KEY); an app without one
 *     seals it with a key drawn from NEXTAUTH_SECRET instead. It leaves the
 *     server once, at enrolment, to be put into the app.
 *   - BACKUP CODES: one-time, given at enrolment and shown once. Only a keyed
 *     digest of each is kept, so a leaked row is no way in.
 *   - The otpauth:// address an app reads from a QR code, drawn in the
 *     browser (`lib/qr.ts`) — no third party sees the secret.
 *
 * Forge runtime — do not remove.
 */
import { createCipheriv, createDecipheriv, createHash, createHmac, randomBytes, randomInt, timingSafeEqual } from "node:crypto";
import { decryptSensitive, encryptSensitive } from "@/lib/sensitive-crypto";

export const STEP_SECONDS = 30;
export const DIGITS = 6;
/** Steps either side of now a code is still taken for (RFC 6238 §5.2). */
export const DRIFT_STEPS = 1;
const ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

// ── Base32 (RFC 4648), as every authenticator app reads a secret ───────────

export function base32Encode(bytes: Uint8Array): string {
  let out = "", bits = 0, value = 0;
  for (const b of bytes) {
    value = ((value << 8) | b) & 0xffff; bits += 8;
    while (bits >= 5) { out += ALPHABET[(value >>> (bits - 5)) & 31]; bits -= 5; }
  }
  if (bits > 0) out += ALPHABET[(value << (5 - bits)) & 31];
  return out;
}

export function base32Decode(text: string): Uint8Array {
  const clean = String(text ?? "").toUpperCase().replace(/[\s=-]/g, "");
  const out: number[] = [];
  let bits = 0, value = 0;
  for (const ch of clean) {
    const i = ALPHABET.indexOf(ch);
    if (i < 0) throw new Error("not a base32 secret");
    value = ((value << 5) | i) & 0xffff; bits += 5;
    if (bits >= 8) { out.push((value >>> (bits - 8)) & 255); bits -= 8; }
  }
  return Uint8Array.from(out);
}

// ── HOTP / TOTP ────────────────────────────────────────────────────────────

export type Hash = "sha1" | "sha256" | "sha512";

/** RFC 4226: the code for one counter value. `algorithm` is for the RFCs'
 *  own test vectors; every authenticator this sets up uses SHA-1. */
export function hotp(key: Uint8Array, counter: number, digits = DIGITS, algorithm: Hash = "sha1"): string {
  const msg = Buffer.alloc(8);
  msg.writeBigUInt64BE(BigInt(Math.floor(counter)));
  const h = createHmac(algorithm, Buffer.from(key)).update(msg).digest();
  const offset = h[h.length - 1] & 0x0f;
  const bin = ((h[offset] & 0x7f) << 24) | (h[offset + 1] << 16) | (h[offset + 2] << 8) | h[offset + 3];
  return String(bin % 10 ** digits).padStart(digits, "0");
}

/** The time step a moment falls in. */
export function stepAt(ms: number, step = STEP_SECONDS): number {
  return Math.floor(ms / 1000 / step);
}

/** RFC 6238: the code a secret shows at a moment. */
export function totp(secret: string | Uint8Array, ms = Date.now(), digits = DIGITS, algorithm: Hash = "sha1"): string {
  const key = typeof secret === "string" ? base32Decode(secret) : secret;
  return hotp(key, stepAt(ms), digits, algorithm);
}

/** A code entered against a secret: the step it matched (kept, so it is not
 *  taken again), or null. A step at or before `lastStep` is spent. */
export function checkTotp(secret: string, entered: unknown, ms = Date.now(), lastStep: number | null = null): number | null {
  const digits = String(entered ?? "").replace(/\D/g, "");
  if (digits.length !== DIGITS) return null;
  const key = base32Decode(secret);
  const now = stepAt(ms);
  for (let d = -DRIFT_STEPS; d <= DRIFT_STEPS; d++) {
    const s = now + d;
    if (lastStep != null && s <= lastStep) continue;
    if (timingSafeEqual(Buffer.from(hotp(key, s)), Buffer.from(digits))) return s;
  }
  return null;
}

/** A new secret: 160 random bits, as RFC 4226 recommends, in base32. */
export function newSecret(): string {
  return base32Encode(randomBytes(20));
}

/** What an authenticator app reads from the QR code. */
export function otpauthUri(o: { issuer: string; account: string; secret: string }): string {
  const issuer = String(o.issuer || "Sign-in").replace(/:/g, " ").trim();
  const label = `${encodeURIComponent(issuer)}:${encodeURIComponent(String(o.account ?? "").trim())}`;
  const q = new URLSearchParams({ secret: o.secret, issuer, algorithm: "SHA1", digits: String(DIGITS), period: String(STEP_SECONDS) });
  return `otpauth://totp/${label}?${q.toString()}`;
}

// ── Backup codes ───────────────────────────────────────────────────────────

/** No 0/o, 1/l/i: a code written on paper is read back right. */
const CODE_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789";

/** `n` one-time codes, "xxxx-xxxx" (about 40 bits each), at most twenty. */
export function newBackupCodes(n: number): string[] {
  const out = new Set<string>();
  const want = Math.max(0, Math.min(20, Math.floor(Number(n) || 0)));
  while (out.size < want) {
    let c = "";
    for (let i = 0; i < 8; i++) c += CODE_LETTERS[randomInt(0, CODE_LETTERS.length)];
    out.add(`${c.slice(0, 4)}-${c.slice(4)}`);
  }
  return [...out];
}

/** A backup code as typed: lower case, no spaces or dashes. */
export function normaliseBackupCode(entered: unknown): string {
  return String(entered ?? "").toLowerCase().replace(/[^a-z0-9]/g, "");
}

/** Looks like a backup code rather than an app's six digits. */
export function isBackupCode(entered: unknown): boolean {
  return normaliseBackupCode(entered).length === 8 && !/^\d+$/.test(normaliseBackupCode(entered));
}

const appSecret = () => process.env.NEXTAUTH_SECRET || "dev-secret";

/** The kept form of a backup code: keyed by the app's secret and the person,
 *  so the list cannot be tried offline nor copied to another account. */
export function backupCodeDigest(personId: string, code: string): string {
  return createHmac("sha256", appSecret()).update(`backup:${personId}:${normaliseBackupCode(code)}`).digest("hex");
}

/** The digests of a fresh list, for the row. */
export function backupCodeDigests(personId: string, codes: string[]): string[] {
  return codes.map((c) => backupCodeDigest(personId, c));
}

/** A backup code entered: the list without it when it is one, else null. */
export function spendBackupCode(personId: string, kept: unknown, entered: unknown): string[] | null {
  const list = Array.isArray(kept) ? kept.map(String) : [];
  const d = backupCodeDigest(personId, String(entered ?? ""));
  const i = list.findIndex((x) => x.length === d.length && timingSafeEqual(Buffer.from(x), Buffer.from(d)));
  return i < 0 ? null : [...list.slice(0, i), ...list.slice(i + 1)];
}

/** How many unused backup codes a person holds. */
export function backupCodesLeft(kept: unknown): number {
  return Array.isArray(kept) ? kept.length : 0;
}

// ── The secret, sealed ─────────────────────────────────────────────────────

/** A key drawn from NEXTAUTH_SECRET, for an app with no sealing key of its own. */
function fallbackKey(): Buffer {
  return createHash("sha256").update(`forge-authenticator:${appSecret()}`).digest();
}

/** The secret as the row keeps it: `s1:` sealed with the app's key, `n1:` with
 *  the fallback (AES-256-GCM either way). */
export async function sealSecret(secret: string): Promise<string> {
  if (process.env.SENSITIVE_ENCRYPTION_KEY) return `s1:${await encryptSensitive(secret)}`;
  const iv = randomBytes(12);
  const c = createCipheriv("aes-256-gcm", fallbackKey(), iv);
  const body = Buffer.concat([c.update(secret, "utf8"), c.final(), c.getAuthTag()]);
  return `n1:${Buffer.concat([iv, body]).toString("base64")}`;
}

/** The secret again, or null when it cannot be opened (another key). */
export async function openSecret(sealed: unknown): Promise<string | null> {
  const s = String(sealed ?? "");
  try {
    if (s.startsWith("s1:")) return await decryptSensitive(s.slice(3));
    if (s.startsWith("n1:")) {
      const raw = Buffer.from(s.slice(3), "base64");
      const iv = raw.subarray(0, 12), tag = raw.subarray(raw.length - 16), body = raw.subarray(12, raw.length - 16);
      const d = createDecipheriv("aes-256-gcm", fallbackKey(), iv);
      d.setAuthTag(tag);
      return Buffer.concat([d.update(body), d.final()]).toString("utf8");
    }
  } catch (err) {
    console.warn("[auth] an authenticator secret could not be opened:", err instanceof Error ? err.message : err);
  }
  return null;
}
