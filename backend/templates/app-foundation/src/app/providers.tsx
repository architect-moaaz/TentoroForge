"use client";

import { SessionProvider } from "next-auth/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Toaster } from "sonner";
import { useState } from "react";
// Side-effect import — installs window.error + unhandledrejection handlers
// so any browser-side crash reports to Forge's self-healing endpoint. The
// module SSR-guards itself, so this is safe in a server component too.
import "@/lib/error_reporter";
// Side-effect import — the app's own `/api/...` requests go under the
// Preview's base path (a no-op wherever there is none).
import "@/lib/base_path_fetch";
import { PwaRegister } from "@/components/PwaRegister";
// A session's limits where a role's sign-in rule sets them (`signIn.roleRules`):
// the browser signs out when idle or out of time, and says why. Nothing otherwise.
import { SessionLimits } from "@/sdk/auth";

export function Providers({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { staleTime: 60_000, retry: 1 },
        },
      })
  );

  return (
    <SessionProvider basePath={`${process.env.NEXT_PUBLIC_BASE_PATH ?? ""}/api/auth`}>
      <SessionLimits />
      <QueryClientProvider client={queryClient}>
        <PwaRegister />
        {children}
        <Toaster position="top-right" richColors />
      </QueryClientProvider>
    </SessionProvider>
  );
}
