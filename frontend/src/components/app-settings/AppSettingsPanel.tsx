"use client";

/**
 * App settings — the app's own settings, one section per concern. Domains is
 * the first: the same panel the Publish dialog's Custom domain card shows.
 */
import { Bot, Code2, GitBranch, Globe, KeyRound, Languages, LogIn, Mail, Plug, Rocket, Search, ShieldCheck } from "lucide-react";

import { ApiKeysSection } from "@/components/app-settings/ApiKeysSection";
import { AssistantsSection } from "@/components/app-settings/AssistantsSection";
import { ConnectionsSection } from "@/components/app-settings/ConnectionsSection";
import { EmailsSection } from "@/components/app-settings/EmailsSection";
import { EmbedsSection } from "@/components/app-settings/EmbedsSection";
import { GitSection } from "@/components/app-settings/GitSection";
import { LanguagesSection } from "@/components/app-settings/LanguagesSection";
import { SeoSection } from "@/components/app-settings/SeoSection";
import { PermissionsSection } from "@/components/app-settings/PermissionsSection";
import { SignInSection } from "@/components/app-settings/SignInSection";
import { DomainsPanel } from "@/components/deploy/DomainsPanel";
import { DeployRegionPicker, PublishTargetSwitch, SidesSummary, usePublishStatus } from "@/components/deploy/PublishSides";
import { useAppSettingsStore, type AppSettingsSection } from "@/stores/appSettings";

const SECTIONS: { id: AppSettingsSection; label: string; icon: typeof Globe }[] = [
  { id: "publishing", label: "Publishing", icon: Rocket },
  { id: "domains", label: "Domains", icon: Globe },
  { id: "connections", label: "Connections", icon: Plug },
  { id: "assistants", label: "AI assistants", icon: Bot },
  { id: "api-keys", label: "API keys", icon: KeyRound },
  { id: "embeds", label: "Embeds", icon: Code2 },
  { id: "emails", label: "Emails", icon: Mail },
  { id: "sign-in", label: "Sign-in", icon: LogIn },
  { id: "languages", label: "Languages", icon: Languages },
  { id: "seo", label: "SEO", icon: Search },
  { id: "git", label: "Code & Git", icon: GitBranch },
  { id: "permissions", label: "Permissions", icon: ShieldCheck },
];

/** Test and Production: where Publish sends the app, and what each side runs. */
function PublishingSection({ projectId }: { projectId: string }) {
  const { data, isLoading, error } = usePublishStatus(projectId);
  if (isLoading) return <p className="text-sm text-slate-500">Reading where the app is published…</p>;
  if (error || !data) return <p className="text-sm text-red-700 dark:text-red-300">Could not read where the app is published.</p>;
  return (
    <div className="space-y-4">
      <PublishTargetSwitch projectId={projectId} value={data.target} />
      <SidesSummary status={data} />
      <DeployRegionPicker projectId={projectId} state={data.region} />
      <ul className="list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-300">
        <li>
          <b>Test</b>: Publish puts the app at its own address with its own demo data. The live app, its data and its
          users are not touched. Payments use Stripe test mode, or a stand-in that charges nobody; email goes only to
          your organisation&rsquo;s members; every page says &ldquo;Test version&rdquo;.
        </li>
        <li>
          <b>Production</b>: Publish updates the live app, at its own address and domains, with its real data.
        </li>
        <li>
          From Test, <b>Promote to Production</b> in the Publish dialog sends exactly what Test runs to the live app.
        </li>
      </ul>
    </div>
  );
}

export function AppSettingsPanel({ projectId }: { projectId: string }) {
  const section = useAppSettingsStore((s) => s.section);
  const open = useAppSettingsStore((s) => s.open);

  return (
    <div className="flex h-full min-h-0 flex-col md:flex-row">
      <nav aria-label="App settings" className="flex shrink-0 gap-1 border-b border-slate-200 p-3 md:w-48 md:flex-col md:border-b-0 md:border-r dark:border-slate-800">
        <h2 className="sr-only">App settings</h2>
        {SECTIONS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            onClick={() => open(id)}
            aria-current={section === id ? "page" : undefined}
            className={`flex items-center gap-2 rounded-md px-2.5 py-1.5 text-sm ${
              section === id
                ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900"
                : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
            }`}
          >
            <Icon className="h-4 w-4" /> {label}
          </button>
        ))}
      </nav>
      <div className="min-h-0 flex-1 overflow-y-auto p-6">
        {section === "publishing" && (
          <section className="mx-auto max-w-2xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">Publishing</h3>
              <p className="text-sm text-slate-500">Where Publish sends the app: its test version, or the live app.</p>
            </header>
            <PublishingSection projectId={projectId} />
          </section>
        )}
        {section === "connections" && (
          <section className="mx-auto max-w-2xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">Connections</h3>
              <p className="text-sm text-slate-500">
                Which of your organisation&rsquo;s connections the app uses, for its test version and for the live app.
              </p>
            </header>
            <ConnectionsSection projectId={projectId} />
          </section>
        )}
        {section === "assistants" && (
          <section className="mx-auto max-w-2xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">AI assistants</h3>
              <p className="text-sm text-slate-500">Whether Claude, or any MCP client, may use this app for its people.</p>
            </header>
            <AssistantsSection projectId={projectId} />
          </section>
        )}
        {section === "api-keys" && (
          <section className="mx-auto max-w-2xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">API keys</h3>
              <p className="text-sm text-slate-500">For other systems that call this app&rsquo;s data without a person signed in.</p>
            </header>
            <ApiKeysSection projectId={projectId} />
          </section>
        )}
        {section === "embeds" && (
          <section className="mx-auto max-w-2xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">Embeds</h3>
              <p className="text-sm text-slate-500">Show the app&rsquo;s public pages and data on another website.</p>
            </header>
            <EmbedsSection projectId={projectId} />
          </section>
        )}
        {section === "emails" && (
          <section className="mx-auto max-w-6xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">Emails</h3>
              <p className="text-sm text-slate-500">
                How the app&rsquo;s emails look. The words still come from where each one is sent: a workflow&rsquo;s
                email step, or the sign-in and invitation messages. You can also ask Smith to change it.
              </p>
            </header>
            <EmailsSection projectId={projectId} />
          </section>
        )}
        {section === "sign-in" && (
          <section className="mx-auto max-w-2xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">Sign-in</h3>
              <p className="text-sm text-slate-500">How people sign in to the app: email, or their Google, Microsoft, LinkedIn or company account.</p>
            </header>
            <SignInSection projectId={projectId} />
          </section>
        )}
        {section === "languages" && (
          <section className="mx-auto max-w-4xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">Languages</h3>
              <p className="text-sm text-slate-500">
                The languages the app is shown in, and every word it shows in each. You can also ask Smith to change them.
              </p>
            </header>
            <LanguagesSection projectId={projectId} />
          </section>
        )}
        {section === "seo" && (
          <section className="mx-auto max-w-4xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">SEO</h3>
              <p className="text-sm text-slate-500">
                How the app appears in search and when a link to it is shared: each page&rsquo;s title and description,
                the shared picture, and the tags put on every page.
              </p>
            </header>
            <SeoSection projectId={projectId} />
          </section>
        )}
        {section === "git" && (
          <section className="mx-auto max-w-2xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">Code &amp; Git</h3>
              <p className="text-sm text-slate-500">
                The app&rsquo;s code in your organisation&rsquo;s own GitHub repository: Forge&rsquo;s changes go there
                as a pull request, and changes made there come back into the app.
              </p>
            </header>
            <GitSection projectId={projectId} />
          </section>
        )}
        {section === "permissions" && (
          <section className="mx-auto max-w-6xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">Permissions</h3>
              <p className="text-sm text-slate-500">
                Which of the app&rsquo;s roles may do what: its records, its processes, its modules and the parts of its
                screens. The app&rsquo;s buttons, server and processes all follow it. You can also ask Smith to change it.
              </p>
            </header>
            <PermissionsSection projectId={projectId} />
          </section>
        )}
        {section === "domains" && (
          <section className="mx-auto max-w-2xl space-y-4">
            <header>
              <h3 className="text-base font-semibold">Domains</h3>
              <p className="text-sm text-slate-500">Where people open the app.</p>
            </header>
            <DomainsPanel projectId={projectId} />
          </section>
        )}
      </div>
    </div>
  );
}
