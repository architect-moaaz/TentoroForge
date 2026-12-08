"use client";

/** /org/[orgId]/settings/skills — see `components/skills/SkillsSettings`. */
import { use } from "react";
import { SkillsSettings } from "@/components/skills/SkillsSettings";

export default function SkillsSettingsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <SkillsSettings orgId={orgId} />;
}
