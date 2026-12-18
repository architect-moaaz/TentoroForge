// Written by the Blueprint projection (project_sign_in). This default: email
// and password only. Edit the Blueprint, not this file.
export interface SsoEntry {
  id: string;
  name: string;
  kind: "oidc" | "saml";
  provider: "entra" | "microsoft" | "google" | "linkedin" | "okta" | "oidc" | "saml";
  /** The NAMES of the environment variables the provider is reached with. */
  issuerKey: string;
  clientIdKey: string;
  clientSecretKey: string;
  domains: string[];
  roleFrom: { claim: string; map: Record<string, string>; default: string | null } | null;
  provisioning: "invite_only" | "just_in_time";
  /** The role a person the provider makes starts with, when no group names one. */
  signUpRole?: string;
}
/** `verifyEmail`: a new account enters a six-digit code sent to its address
 *  before it reaches anything; `verifyPath` is the page that asks for it. */
/** What every route that sets a password requires of it (`signIn.passwordRules`). */
export interface PasswordRules { minLength: number; maxLength: number; upper: boolean; lower: boolean; number: boolean; symbol: boolean }
export interface SignInPolicy { password: boolean; magicLink: boolean; sso: SsoEntry[]; verifyEmail?: boolean; verifyPath?: string; passwordRules?: PasswordRules }
export const SIGN_IN: SignInPolicy = {
  password: true, magicLink: false, sso: [],
  passwordRules: { minLength: 8, maxLength: 128, upper: false, lower: false, number: false, symbol: false },
};
