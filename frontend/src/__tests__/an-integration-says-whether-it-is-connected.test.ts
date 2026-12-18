/**
 * The integrations page used to be one column of every key as a bare input.
 * Now each provider is a card that says whether it is connected, and the
 * rule for that lives in one place.
 */
import { describe, expect, it } from "vitest";
import { GROUPS, PROVIDERS, infoFor, lastUpdated, statusOf, type IntegrationEntry } from "@/app/org/[orgId]/settings/integrations/catalogue";

const e = (key: string, is_set: boolean, required = false, updated_at: string | null = null): IntegrationEntry =>
  ({ provider: "x", key, label: key, kind: "text", required, default: null, help_url: null, options: null, is_set, updated_at });

describe("an integration says whether it is connected", () => {
  it("is connected when every required key is set", () => {
    expect(statusOf([e("KEY", true, true), e("MODEL", false)])).toBe("connected");
  });
  it("needs attention when something is set but a required key is not", () => {
    expect(statusOf([e("KEY", false, true), e("MODEL", true)])).toBe("partial");
  });
  it("is connected when all keys are optional and one is set, and not set up when none is", () => {
    expect(statusOf([e("HOST", true), e("PORT", false)])).toBe("connected");
    expect(statusOf([e("HOST", false), e("PORT", false)])).toBe("unset");
  });
  it("reports the latest change across its keys", () => {
    expect(lastUpdated([e("A", true, false, "2026-10-01T00:00:00Z"), e("B", true, false, "2026-10-16T00:00:00Z")])).toBe("2026-10-16T00:00:00Z");
    expect(lastUpdated([e("A", false)])).toBeNull();
  });
  it("names every provider the pipeline knows, and files an unknown one under Platform", () => {
    for (const p of ["resend", "smtp", "msgraph", "anthropic", "embeddings", "stripe", "figma", "uxpilot", "unsplash", "s3", "paddleocr", "cloudflare", "route53", "godaddy",
                     "expo_eas", "apple_asc", "google_play", "cron", "push", "encryption", "mcp"]) {
      expect(PROVIDERS[p]?.name, p).toBeTruthy();
      expect(GROUPS.some((g) => g.id === PROVIDERS[p].group), p).toBe(true);
    }
    expect(infoFor("something_new")).toMatchObject({ name: "something_new", group: "platform" });
  });
  it("offers Microsoft 365 by its API with the steps to set it up, connected only with all three keys", () => {
    const info = PROVIDERS.msgraph;
    expect(info.name).toBe("Microsoft 365 (Outlook API)");
    expect(info.group).toBe("email");
    for (const step of ["Microsoft Entra", "Mail.Send", "admin consent", "client secret", "application access policy"]) {
      expect(info.note, step).toContain(step);
    }
    // The registry marks the three keys required within this card.
    const keys = [e("MSGRAPH_TENANT_ID", true, true), e("MSGRAPH_CLIENT_ID", false, true), e("MSGRAPH_CLIENT_SECRET", true, true)];
    expect(statusOf(keys)).toBe("partial");
    expect(statusOf(keys.map((k) => ({ ...k, is_set: true })))).toBe("connected");
    // The signed-in mailbox is optional: the card is connected without it.
    const signedIn = [...keys.map((k) => ({ ...k, is_set: true })), e("MSGRAPH_REFRESH_TOKEN", false), e("MSGRAPH_REFRESH_TOKEN_ISSUED_AT", false)];
    expect(statusOf(signedIn)).toBe("connected");
  });
  it("says when a signed-in mailbox is the way, and what to do after a password change", () => {
    const note = PROVIDERS.msgraph.note ?? "";
    for (const step of ["GoDaddy", "delegated permission Mail.Send", "Web redirect URI", "Sign in with Microsoft", "password changes", "publish the apps again"]) {
      expect(note, step).toContain(step);
    }
  });
});

import { signInLine } from "@/components/integrations/MicrosoftSignIn";

describe("Sign in with Microsoft says where it stands", () => {
  const base = { redirect_uri: "https://forge.example/api/integrations/msgraph/oauth/callback", missing: [], signed_in: false, signed_in_at: null };
  it("asks for the card's keys first", () => {
    expect(signInLine({ ...base, missing: ["MSGRAPH_CLIENT_SECRET"] })).toContain("Set MSGRAPH_CLIENT_SECRET above");
  });
  it("says the application signs in as itself while no mailbox is signed in", () => {
    expect(signInLine(base)).toContain("application itself");
  });
  it("says a new sign-in reaches a published app when it is published again", () => {
    expect(signInLine({ ...base, signed_in: true, signed_in_at: "2026-12-18T09:00:00+00:00" })).toContain("Publish each app again");
  });
});

import { matches } from "@/app/org/[orgId]/settings/integrations/catalogue";

describe("the search finds a provider by what the person knows it as", () => {
  const s3 = [{ key: "AWS_SECRET_ACCESS_KEY", label: "AWS secret access key" }, { key: "FORGE_S3_BUCKET", label: "S3 bucket" }];
  it("matches the name, the purpose, the group, the id and the keys", () => {
    expect(matches("s3", s3, "amazon")).toBe(true);       // the name
    expect(matches("s3", s3, "upload")).toBe(true);       // what it is for
    expect(matches("s3", s3, "files")).toBe(true);        // the group
    expect(matches("s3", s3, "aws_secret")).toBe(true);   // a key
    expect(matches("apple_asc", [], "app store")).toBe(true);
    expect(matches("s3", s3, "payments")).toBe(false);
  });
  it("needs every word, in any order, and an empty search matches all", () => {
    expect(matches("s3", s3, "secret aws")).toBe(true);
    expect(matches("s3", s3, "aws stripe")).toBe(false);
    expect(matches("s3", s3, "   ")).toBe(true);
  });
});
