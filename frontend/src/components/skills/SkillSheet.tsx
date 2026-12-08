"use client";

/**
 * One skill, read in full: what it is, where it came from (author, licence,
 * the exact commit), and the SKILL.md itself — so nobody turns on guidance
 * they have not been able to read.
 */
import { useQuery } from "@tanstack/react-query";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ExternalLink, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { compactStars, safeSourceUrl, timeAgo, type Skill } from "@/lib/skills";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";

export function SkillSheet({
  orgId, skill, open, onOpenChange, actions,
}: {
  orgId: string;
  skill: Skill | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Buttons for the footer: switch on, remove… */
  actions?: React.ReactNode;
}) {
  const { data, isLoading, isError } = useQuery<Skill>({
    queryKey: ["skill-detail", orgId, skill?.ref],
    queryFn: () => api.get<Skill>(`/api/orgs/${orgId}/skills/${skill!.source}/${skill!.slug}`),
    enabled: open && !!skill && !!orgId,
    staleTime: 5_000,
  });
  const link = skill ? safeSourceUrl(skill.source_url) : "";
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 sm:max-w-2xl" data-testid="skill-sheet">
        {!skill && <SheetTitle className="sr-only">Skill</SheetTitle>}
        {skill && (
          <>
            <SheetHeader className="border-b pb-4">
              <SheetTitle>{skill.name}</SheetTitle>
              <SheetDescription>{skill.summary}</SheetDescription>
              <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs text-muted-foreground">
                <dt>Category</dt><dd>{skill.category_name}</dd>
                <dt>Used by</dt>
                <dd data-testid="skill-used-by">
                  {(skill.applies_to ?? []).length > 0
                    ? (skill.applies_to ?? []).join(" · ")
                    : "Smith only: it guides your changes in chat, not the first build"}
                </dd>
                {skill.origin === "created" ? (
                  <>
                    <dt>Written by</dt><dd data-testid="skill-written-by">{skill.author || "Your team"}</dd>
                    {skill.updated_at && <><dt>Updated</dt><dd>{timeAgo(skill.updated_at)}</dd></>}
                    <dt>Visible to</dt><dd>Everyone in your organisation</dd>
                  </>
                ) : (
                  <>
                    <dt>Author</dt><dd>{skill.author || "—"}</dd>
                    {(skill.stars ?? 0) > 0 && (<><dt>GitHub stars</dt><dd>{compactStars(skill.stars ?? 0)} (source repository)</dd></>)}
                    <dt>Licence</dt><dd>{skill.license || "not stated"}</dd>
                    <dt>Version</dt><dd className="font-mono">{skill.source_ref.slice(0, 7) || "—"}</dd>
                  </>
                )}
                {link && (
                  <>
                    <dt>Source</dt>
                    <dd>
                      <a href={link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 underline underline-offset-2">
                        GitHub <ExternalLink className="h-3 w-3" />
                      </a>
                    </dd>
                  </>
                )}
              </dl>
            </SheetHeader>
            <div className="min-h-0 flex-1 overflow-y-auto py-4 pr-1">
              {isLoading && <p className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" />Loading…</p>}
              {isError && <p className="text-sm text-red-600">This skill could not be loaded.</p>}
              {data?.body && (
                <article className="prose prose-sm max-w-none dark:prose-invert" data-testid="skill-body">
                  <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml disallowedElements={["img"]} unwrapDisallowed>{data.body}</ReactMarkdown>
                </article>
              )}
            </div>
            {actions && <div className="flex flex-wrap items-center justify-end gap-2 border-t pt-4">{actions}</div>}
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}
