import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

export interface MyPlace {
  role: string;
  is_admin: boolean;
  /** Requests to open an app that wait for an answer; told to admins only. */
  waiting: number;
}

/** The signed-in person in this organisation. Until it is known nobody is an
 *  admin, so a member never sees a button that would only be refused. */
export function useMyPlace(orgId: string) {
  const { data } = useQuery({
    queryKey: ["org", orgId, "my-place"],
    queryFn: () => api.get<MyPlace>(`/api/orgs/${orgId}/my-place`),
    refetchInterval: 60_000,
  });
  return { isAdmin: data?.is_admin ?? false, known: !!data, waiting: data?.waiting ?? 0 };
}
