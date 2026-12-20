/** The organisation's connected systems that offer workflow actions, remembered for the step contract readers. */
import { useQuery } from "@tanstack/react-query";
import { connectionsApi, connectionsKey } from "@/lib/connections";
import { connectedSystems, rememberConnectors, type ConnectorCard } from "./connectorActions";

export function useConnectedSystems(orgId: string | undefined) {
  const q = useQuery({
    queryKey: connectionsKey(orgId ?? ""),
    queryFn: () => connectionsApi.list(orgId as string),
    enabled: !!orgId,
    staleTime: 60_000,
  });
  const cards = (q.data as unknown as { connectors?: ConnectorCard[] } | undefined)?.connectors;
  rememberConnectors(cards);
  return { systems: connectedSystems(q.data as never), all: cards ?? [], loading: q.isLoading };
}

