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
 * Only `send_email` calls this, after it has settled the words, the layout and
 * the recipients; it answers in the same terms SMTP and Resend do — sent with
 * an id, or refused with words an owner can act on.
 */

export type GraphCredentials = { tenant: string; clientId: string; clientSecret: string };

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

const GRAPH = "https://graph.microsoft.com/v1.0";

// ONE TOKEN, KEPT UNTIL SHORTLY BEFORE IT EXPIRES. A token lives about an hour;
// asking Entra for a new one on every email would double the calls a busy
// process makes and run into Entra's own throttling. Keyed by the credential,
// so a key changed on the platform is used from the next send.
let _token: { key: string; value: string; until: number } | null = null;
const EARLY_MS = 5 * 60 * 1000;

/** For tests: forget the kept token. */
export function forgetGraphToken(): void {
  _token = null;
}

/** `Name <a@b.com>` → { address, name }; a bare address has no name. */
export function mailboxOf(from: string): { address: string; name: string } {
  const s = String(from ?? "").trim();
  const m = /^(.*?)<\s*([^<>\s]+@[^<>\s]+)\s*>\s*$/.exec(s);
  if (m) return { address: m[2], name: m[1].trim().replace(/^"(.*)"$/, "$1").trim() };
  return { address: s, name: "" };
}

/** Graph's own words for a failure: `code: message`, or the token endpoint's `error: description`. */
async function errorOf(res: Response): Promise<string> {
  const j: any = await res.json().catch(() => null);
  const err = j?.error;
  if (err && typeof err === "object") {
    return [err.code, err.message].filter(Boolean).join(": ").slice(0, 300);
  }
  if (typeof err === "string") {
    // Entra appends a trace id, a correlation id and a timestamp on new lines;
    // the first line is the reason.
    const first = String(j?.error_description ?? "").split(/\r?\n/)[0];
    return [err, first].filter(Boolean).join(": ").slice(0, 300);
  }
  return "";
}

async function tokenFor(creds: GraphCredentials): Promise<{ token: string } | { refused: string }> {
  const key = `${creds.tenant}|${creds.clientId}|${creds.clientSecret}`;
  if (_token && _token.key === key && Date.now() < _token.until) return { token: _token.value };
  const res = await fetch(`https://login.microsoftonline.com/${encodeURIComponent(creds.tenant)}/oauth2/v2.0/token`, {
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
  _token = { key, value, until: Date.now() + Math.max(0, life - EARLY_MS) };
  return { token: value };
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

/** Send one message as the mailbox `mail.from` names. Never throws. */
export async function sendThroughGraph(creds: GraphCredentials, mail: GraphMail): Promise<GraphOutcome> {
  const who = mail.name || "Microsoft 365";
  const sender = mailboxOf(mail.from);
  if (!sender.address || !sender.address.includes("@")) {
    return { sent: false, refused: "Microsoft 365 sends as one mailbox, and FORGE_EMAIL_FROM (that mailbox's address) is not set" };
  }
  const tooBig = mail.files.find((f) => f.content.length > SESSION_MAX);
  if (tooBig) {
    return { sent: false, refused: `Microsoft 365 takes files of up to 150 MB, and ${tooBig.filename} is larger` };
  }
  try {
    const got = await tokenFor(creds);
    if ("refused" in got) return { sent: false, refused: got.refused };
    const auth = { Authorization: `Bearer ${got.token}` };
    const json = { ...auth, "Content-Type": "application/json" };
    // The address as Graph's own examples write it (`/users/a@b.com`); any
    // other character a mailbox name can hold is escaped.
    const user = `${GRAPH}/users/${encodeURIComponent(sender.address).replace(/%40/g, "@")}`;
    const message: Record<string, unknown> = {
      subject: mail.subject,
      body: { contentType: "HTML", content: mail.html },
      toRecipients: mail.to.split(",").map((a) => a.trim()).filter(Boolean)
        .map((address) => ({ emailAddress: { address } })),
      // The name people see beside the address, when the owner wrote one.
      ...(sender.name ? { from: { emailAddress: { address: sender.address, name: sender.name } } } : {}),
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
