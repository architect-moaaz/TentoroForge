/**
 * MAIL THROUGH MICROSOFT 365 WITHOUT SIGNING IN TO THE MAILBOX (Microsoft Graph).
 *
 * An organisation's Microsoft 365 mailbox can refuse SMTP outright: a tenant
 * with federated sign-in and a code emailed at every sign-in answers SMTP AUTH
 * with `535 5.7.139`, and no password will ever get past it. Graph's
 * application permission `Mail.Send` needs no mailbox sign-in at all: the
 * application signs in as itself (client credentials, registered once in
 * Microsoft Entra) and sends AS the mailbox `FORGE_EMAIL_FROM` names.
 *
 * TWO WAYS TO SIGN IN, ONE WAY TO SEND.
 *
 *   - THE APPLICATION ITSELF (application permission Mail.Send): no mailbox
 *     sign-in, sends as any mailbox the permission reaches. Needs a Global
 *     Administrator's consent.
 *   - ONE SIGNED-IN MAILBOX (delegated Mail.Send, "Send mail as a user"): a
 *     person signs in once with Microsoft from Forge's Integrations settings and
 *     the app sends as that mailbox. A Microsoft 365 resold by GoDaddy (and other
 *     resellers) keeps Global Administrator for the reseller's own service
 *     principals, so the customer can never consent to an application
 *     permission ("can only be performed by an administrator"); a delegated
 *     permission needs no administrator, and the mailbox's owner consents.
 *
 * `MSGRAPH_REFRESH_TOKEN` set means the second; unset, the first, unchanged.
 *
 * Only `send_email` calls this, after it has settled the words, the layout and
 * the recipients; it answers in the same terms SMTP and Resend do — sent with
 * an id, or refused with words an owner can act on.
 */

export type GraphCredentials = {
  tenant: string;
  clientId: string;
  clientSecret: string;
  /** The signed-in mailbox's refresh token, as the environment carries it. */
  refreshToken?: string;
  /** When Forge's sign-in issued it (ms), so the newer of it and the kept one is used. */
  refreshIssuedAt?: number;
};

export type GraphFile = {
  filename: string;
  content: Buffer;
  contentType: string;
  /** Set for a picture the HTML shows in place (`<img src="cid:…">`). */
  cid?: string;
};

export type GraphMail = {
  /** `FORGE_EMAIL_FROM` as the owner wrote it: `a@b.com` or `Name <a@b.com>`. */
  from: string;
  /** Comma-separated, as the rest of the step carries it. */
  to: string;
  subject: string;
  html: string;
  files: GraphFile[];
  /** The service as the owner named it, for the refusal's words. */
  name?: string;
};

export type GraphOutcome = { sent: true; messageId: string | null } | { sent: false; refused: string };

/** One send's credential: a bearer token, and in the signed-in mode the mailbox it is for. */
type Signed = { token: string; mailbox: string | null };

const GRAPH = "https://graph.microsoft.com/v1.0";

// ONE TOKEN, KEPT UNTIL SHORTLY BEFORE IT EXPIRES. A token lives about an hour;
// asking Entra for a new one on every email would double the calls a busy
// process makes and run into Entra's own throttling. Keyed by the credential,
// so a key changed on the platform is used from the next send.
let _token: { key: string; value: string; until: number; mailbox: string | null } | null = null;
const EARLY_MS = 5 * 60 * 1000;
// The newest refresh token this instance has seen, for the next refresh here.
let _refresh: { key: string; token: string; issuedAt: number; mailbox: string | null } | null = null;

/** For tests: forget the kept tokens (this instance's memory, not the database). */
export function forgetGraphToken(): void {
  _token = null;
  _refresh = null;
}

const DELEGATED_SCOPE = "offline_access https://graph.microsoft.com/Mail.Send";
const tokenUrl = (tenant: string) => `https://login.microsoftonline.com/${encodeURIComponent(tenant)}/oauth2/v2.0/token`;

/** `Name <a@b.com>` → { address, name }; a bare address has no name. */
export function mailboxOf(from: string): { address: string; name: string } {
  const s = String(from ?? "").trim();
  const m = /^(.*?)<\s*([^<>\s]+@[^<>\s]+)\s*>\s*$/.exec(s);
  if (m) return { address: m[2], name: m[1].trim().replace(/^"(.*)"$/, "$1").trim() };
  return { address: s, name: "" };
}

/** Graph's own words for a failure: `code: message`, or the token endpoint's `error: description`. */
async function errorOf(res: Response): Promise<string> {
  return (await failureOf(res)).text;
}

async function failureOf(res: Response): Promise<{ code: string; text: string }> {
  const j: any = await res.json().catch(() => null);
  const err = j?.error;
  if (err && typeof err === "object") {
    return { code: String(err.code ?? ""), text: [err.code, err.message].filter(Boolean).join(": ").slice(0, 300) };
  }
  if (typeof err === "string") {
    // Entra appends a trace id, a correlation id and a timestamp on new lines;
    // the first line is the reason.
    const first = String(j?.error_description ?? "").split(/\r?\n/)[0];
    return { code: err, text: [err, first].filter(Boolean).join(": ").slice(0, 300) };
  }
  return { code: "", text: "" };
}

/** Who a delegated access token was issued to, from its own claims. Graph's
 *  tokens for a work account are JWTs; one that is not reads as unknown. */
function mailboxOfToken(token: string): string | null {
  try {
    const part = token.split(".")[1];
    if (!part) return null;
    const claims = JSON.parse(Buffer.from(part.replace(/-/g, "+").replace(/_/g, "/"), "base64").toString("utf8"));
    const who = String(claims.upn ?? claims.preferred_username ?? claims.unique_name ?? claims.email ?? "").trim();
    return who.includes("@") ? who : null;
  } catch {
    return null;
  }
}

async function tokenFor(creds: GraphCredentials): Promise<Signed | { refused: string }> {
  if (creds.refreshToken) return delegatedToken(creds);
  const key = `${creds.tenant}|${creds.clientId}|${creds.clientSecret}`;
  if (_token && _token.key === key && Date.now() < _token.until) return { token: _token.value, mailbox: null };
  const res = await fetch(tokenUrl(creds.tenant), {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "client_credentials",
      client_id: creds.clientId,
      client_secret: creds.clientSecret,
      scope: "https://graph.microsoft.com/.default",
    }).toString(),
  });
  if (!res.ok) {
    const why = await errorOf(res);
    return { refused: `Microsoft refused the application's sign-in (HTTP ${res.status}${why ? ` ${why}` : ""})` };
  }
  const j: any = await res.json().catch(() => null);
  const value = String(j?.access_token ?? "");
  if (!value) return { refused: "Microsoft's sign-in answered without a token" };
  const life = Number(j?.expires_in) > 0 ? Number(j.expires_in) * 1000 : 3600 * 1000;
  _token = { key, value, until: Date.now() + Math.max(0, life - EARLY_MS), mailbox: null };
  return { token: value, mailbox: null };
}

/**
 * The signed-in mailbox's access token, from the newest refresh token there is:
 * this instance's, the one kept in the app's database, or the environment's,
 * newest first by when each was issued. Microsoft answers each refresh with a
 * new refresh token, which is kept for the next instance.
 *
 * `invalid_grant` on one is not the end: the database may hold a token from
 * before a password change while the environment carries the administrator's
 * fresh sign-in (or the other way round), so the next candidate is tried.
 * When every one is refused, someone has to sign in again, and the words say so.
 */
async function delegatedToken(creds: GraphCredentials): Promise<Signed | { refused: string }> {
  const key = `delegated|${creds.tenant}|${creds.clientId}|${creds.clientSecret}`;
  if (_token && _token.key === key && Date.now() < _token.until) return { token: _token.value, mailbox: _token.mailbox };
  const storeKey = `msgraph:${creds.tenant}:${creds.clientId}`;
  const store = await import("./msgraph-token-store");
  const kept = await store.readKept(storeKey);
  const mine = _refresh && _refresh.key === storeKey ? _refresh : null;
  const seen = new Set<string>();
  const candidates = [
    ...(mine ? [mine] : []),
    ...(kept ? [kept] : []),
    { token: String(creds.refreshToken), issuedAt: Number(creds.refreshIssuedAt) || 0, mailbox: null as string | null },
  ].sort((a, b) => b.issuedAt - a.issuedAt)
    .filter((c) => c.token && !seen.has(c.token) && Boolean(seen.add(c.token)));
  let known = kept?.mailbox ?? mine?.mailbox ?? null;
  for (const c of candidates) {
    const res = await fetch(tokenUrl(creds.tenant), {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        grant_type: "refresh_token",
        client_id: creds.clientId,
        client_secret: creds.clientSecret,
        refresh_token: c.token,
        scope: DELEGATED_SCOPE,
      }).toString(),
    });
    if (!res.ok) {
      const why = await failureOf(res);
      if (why.code === "invalid_grant") { known = known ?? c.mailbox; continue; }
      return { refused: `Microsoft refused the mailbox's sign-in (HTTP ${res.status}${why.text ? ` ${why.text}` : ""})` };
    }
    const j: any = await res.json().catch(() => null);
    const value = String(j?.access_token ?? "");
    if (!value) return { refused: "Microsoft's sign-in answered without a token" };
    const mailbox = mailboxOfToken(value) ?? c.mailbox ?? known;
    const next = String(j?.refresh_token ?? "");
    if (next && next !== c.token) {
      const fresh = { token: next, issuedAt: Date.now(), mailbox };
      _refresh = { key: storeKey, ...fresh };
      await store.keep(storeKey, fresh);
    }
    const life = Number(j?.expires_in) > 0 ? Number(j.expires_in) * 1000 : 3600 * 1000;
    _token = { key, value, until: Date.now() + Math.max(0, life - EARLY_MS), mailbox };
    return { token: value, mailbox };
  }
  return { refused: `The Microsoft 365 sign-in for ${known ?? "the signed-in mailbox"} has expired or was revoked `
    + "(for example after a password change). Someone must sign in again with Microsoft on Forge "
    + "(Settings → Integrations → Microsoft 365 (Outlook API)) and publish the app again" };
}

function fileAttachment(f: GraphFile, withBytes = true): Record<string, unknown> {
  return {
    "@odata.type": "#microsoft.graph.fileAttachment",
    name: f.filename,
    // A file's own type goes with it (an .html receipt opens as a page);
    // a type nobody recorded is plain bytes.
    contentType: f.contentType || "application/octet-stream",
    ...(withBytes ? { contentBytes: f.content.toString("base64") } : {}),
    // A PICTURE THE BODY SHOWS IN PLACE. `<img src="cid:logo">` finds the file
    // whose contentId is `logo`; without `isInline` the mail client lists it as
    // an attachment and the picture is a broken box.
    ...(f.cid ? { isInline: true, contentId: f.cid } : {}),
  };
}

// THE SIZE A SINGLE SEND CAN CARRY. Graph refuses a request over 4 MB, and the
// files ride in it as base64 (a third larger) next to the body; up to 3 MB of
// base64 goes in one request. Anything larger is sent the long way: a draft,
// each file added to it (a file of 3 MB or more through an upload session, in
// pieces), then the draft is sent.
const INLINE_LIMIT = 3 * 1024 * 1024;
const SESSION_FROM = 3 * 1024 * 1024;
const SESSION_MAX = 150 * 1024 * 1024;
// Graph wants the pieces in multiples of 320 KiB: ten of them is ~3.1 MiB.
const PIECE = 320 * 1024 * 10;

/** Send one message as the mailbox `mail.from` names (the application's own
 *  sign-in), or as the signed-in mailbox (a refresh token). Never throws. */
export async function sendThroughGraph(creds: GraphCredentials, mail: GraphMail): Promise<GraphOutcome> {
  const who = mail.name || "Microsoft 365";
  const delegated = Boolean(creds.refreshToken);
  const sender = mailboxOf(mail.from);
  // The application's own sign-in can send as any mailbox, so it must be told
  // which; a signed-in mailbox IS the sender, and FORGE_EMAIL_FROM is optional.
  if (!delegated && (!sender.address || !sender.address.includes("@"))) {
    return { sent: false, refused: "Microsoft 365 sends as one mailbox, and FORGE_EMAIL_FROM (that mailbox's address) is not set" };
  }
  const tooBig = mail.files.find((f) => f.content.length > SESSION_MAX);
  if (tooBig) {
    return { sent: false, refused: `Microsoft 365 takes files of up to 150 MB, and ${tooBig.filename} is larger` };
  }
  try {
    const got = await tokenFor(creds);
    if ("refused" in got) return { sent: false, refused: got.refused };
    // ONE MAILBOX SIGNED IN, ANOTHER WRITTEN AS THE SENDER: Microsoft would
    // answer ErrorSendAsDenied after the message was built, and the owner would
    // read a code. Said before anything is sent, with both addresses.
    if (delegated && got.mailbox && sender.address.includes("@")
        && sender.address.toLowerCase() !== got.mailbox.toLowerCase()) {
      return { sent: false, refused: `Microsoft 365 is signed in as ${got.mailbox}, and FORGE_EMAIL_FROM is ${sender.address}: `
        + `it sends only as the signed-in mailbox. Set FORGE_EMAIL_FROM to ${got.mailbox}, or sign in with Microsoft as ${sender.address}` };
    }
    const auth = { Authorization: `Bearer ${got.token}` };
    const json = { ...auth, "Content-Type": "application/json" };
    // The address as Graph's own examples write it (`/users/a@b.com`); any
    // other character a mailbox name can hold is escaped. A signed-in mailbox
    // is `/me`.
    const user = delegated ? `${GRAPH}/me` : `${GRAPH}/users/${encodeURIComponent(sender.address).replace(/%40/g, "@")}`;
    const fromAddress = delegated ? (got.mailbox ?? sender.address) : sender.address;
    const message: Record<string, unknown> = {
      subject: mail.subject,
      body: { contentType: "HTML", content: mail.html },
      toRecipients: mail.to.split(",").map((a) => a.trim()).filter(Boolean)
        .map((address) => ({ emailAddress: { address } })),
      // The name people see beside the address, when the owner wrote one.
      ...(sender.name && fromAddress ? { from: { emailAddress: { address: fromAddress, name: sender.name } } } : {}),
    };
    const refusedBy = async (res: Response) => {
      // A token Microsoft no longer accepts (a secret rotated, consent taken
      // back) is not kept for the next message.
      if (res.status === 401) _token = null;
      const why = await errorOf(res);
      return { sent: false as const, refused: `${who} refused the message (HTTP ${res.status}${why ? ` ${why}` : ""})` };
    };

    const carried = mail.files.reduce((n, f) => n + Math.ceil(f.content.length / 3) * 4, 0);
    if (carried <= INLINE_LIMIT) {
      const res = await fetch(`${user}/sendMail`, {
        method: "POST",
        headers: json,
        body: JSON.stringify({
          message: { ...message, ...(mail.files.length ? { attachments: mail.files.map((f) => fileAttachment(f)) } : {}) },
          saveToSentItems: true,
        }),
      });
      // 202 and an empty body: Graph issues no message id for this call, so
      // the request's own id is what a person can quote to Microsoft.
      if (res.status === 202 || res.ok) return { sent: true, messageId: res.headers?.get?.("request-id") ?? null };
      return await refusedBy(res);
    }

    // The long way: a draft in the mailbox, the files added to it, then sent.
    const made = await fetch(`${user}/messages`, { method: "POST", headers: json, body: JSON.stringify(message) });
    if (!made.ok) return await refusedBy(made);
    const draft: any = await made.json().catch(() => null);
    const id = String(draft?.id ?? "");
    if (!id) return { sent: false, refused: "Microsoft 365 made no draft to attach the files to" };
    const msg = `${user}/messages/${encodeURIComponent(id)}`;
    // A message that could not be finished is not left in the mailbox's drafts.
    const abandon = async (out: GraphOutcome) => {
      await fetch(msg, { method: "DELETE", headers: auth }).catch(() => null);
      return out;
    };
    for (const f of mail.files) {
      if (f.content.length < SESSION_FROM) {
        const res = await fetch(`${msg}/attachments`, { method: "POST", headers: json, body: JSON.stringify(fileAttachment(f)) });
        if (!res.ok) return await abandon(await refusedBy(res));
        continue;
      }
      const opened = await fetch(`${msg}/attachments/createUploadSession`, {
        method: "POST",
        headers: json,
        body: JSON.stringify({ AttachmentItem: {
          attachmentType: "file", name: f.filename, size: f.content.length,
          contentType: f.contentType || "application/octet-stream",
          ...(f.cid ? { isInline: true, contentId: f.cid } : {}),
        } }),
      });
      if (!opened.ok) return await abandon(await refusedBy(opened));
      const session: any = await opened.json().catch(() => null);
      const url = String(session?.uploadUrl ?? "");
      if (!url) return await abandon({ sent: false, refused: `Microsoft 365 opened no upload for ${f.filename}` });
      for (let start = 0; start < f.content.length; start += PIECE) {
        const piece = f.content.subarray(start, Math.min(start + PIECE, f.content.length));
        // The upload address carries its own authorisation; Graph refuses a
        // piece that also carries the bearer token.
        const put = await fetch(url, {
          method: "PUT",
          headers: {
            "Content-Type": "application/octet-stream",
            "Content-Length": String(piece.length),
            "Content-Range": `bytes ${start}-${start + piece.length - 1}/${f.content.length}`,
          },
          // A copy the fetch types accept as a body on every TypeScript lib.
          body: Uint8Array.from(piece),
        });
        if (!put.ok) return await abandon(await refusedBy(put));
      }
    }
    const sent = await fetch(`${msg}/send`, { method: "POST", headers: auth });
    if (sent.status === 202 || sent.ok) {
      return { sent: true, messageId: String(draft?.internetMessageId ?? "") || id };
    }
    return await abandon(await refusedBy(sent));
  } catch (e) {
    return { sent: false, refused: `${who} could not be reached (${e instanceof Error ? e.message : String(e)})` };
  }
}
