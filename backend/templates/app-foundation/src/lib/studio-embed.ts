/**
 * Saying to Forge's Data Studio who is signed in here, for a board placed on one of this app's pages
 * (docs/plans/2026-12-22-data-studio-bi.md §4.4).
 *
 * The app signs `<board embed>|<email>|<expiry>` with its own FORGE_STUDIO_KEY — the key Data Studio already carries
 * to this app's door — and Studio, which keeps the same key sealed, checks it. Nothing else is sent: Studio then asks
 * each app on the board, through its own door and as this person, which rows they may see.
 *
 * Platform file: every app carries it and the platform replaces it.
 */
import { createHmac } from "crypto";

/** How long a signed "who is here" lasts, in seconds: long enough for the frame to open. */
export const EMBED_SIGNATURE_LIFE = 300;

export function signEmbed(key: string, embed: string, email: string, now: number = Date.now()): string {
  const who = email.trim().toLowerCase();
  const exp = Math.floor(now / 1000) + EMBED_SIGNATURE_LIFE;
  const sig = createHmac("sha256", key).update(`${embed}|${who}|${exp}`).digest("base64url");
  return `v1.${Buffer.from(who, "utf8").toString("base64url")}.${exp}.${sig}`;
}
