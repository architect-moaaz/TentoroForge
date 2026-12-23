"use client";
// Under a report's or board's name: the agreed terms it uses (so a reader knows which numbers are the
// organisation's), and how much it is opened — what a data owner looks at before trusting or retiring it.

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ago, studio2 } from "@/lib/data-studio";
import { Facts } from "@/components/data-studio/kit";

export function ItemFacts({ orgId, id }: { orgId: string; id: string }) {
  const lineage = useQuery({ queryKey: ["studio-lineage", orgId, id], queryFn: () => studio2.lineage(orgId, id) });
  const usage = useQuery({ queryKey: ["studio-usage", orgId, id], queryFn: () => studio2.usage(orgId, id) });
  const terms = (lineage.data?.uses ?? []).filter((u) => u.kind === "term");
  const seen = new Set<string>();
  const unique = terms.filter((t) => (seen.has(t.name.toLowerCase()) ? false : (seen.add(t.name.toLowerCase()), true)));
  const u = usage.data;
  if (!unique.length && !u) return null;
  return (
    <Facts items={[
      unique.length > 0 && (
        <span>
          Uses {unique.map((t, i) => (
            <span key={t.name}>{i ? ", " : ""}{t.missing
              ? <span className="text-ds-bad" title="This term is not agreed any more">{t.name} (gone)</span>
              : <Link className="text-ds-ink hover:underline" href={`/org/${orgId}/data-studio/terms`}>{t.name}</Link>}</span>
          ))}
        </span>
      ),
      u && (u.opens_30d
        ? `Opened ${u.opens_30d} time${u.opens_30d === 1 ? "" : "s"} by ${u.people_30d} ${u.people_30d === 1 ? "person" : "people"} in 30 days`
        : u.last_opened ? `Last opened ${ago(u.last_opened)}` : "Not opened yet"),
    ]} />
  );
}
