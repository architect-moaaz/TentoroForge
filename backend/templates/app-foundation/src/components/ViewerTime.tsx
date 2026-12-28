"use client";
// THE VIEWER'S TIME ZONE AND LANGUAGE, told to the server (`forge-tz`), so the
// dates it draws match the ones this browser draws (`lib/viewer-time.ts`).
// Written when it changes — a laptop that travels, a language switched.
// Renders nothing. Platform runtime — do not remove.
//
// AND EVERY PAGE IN THE CHOSEN LANGUAGE (2026-12-28): mounted in the root
// layout of every app, it carries `DrawnWords`, so the app's word table (App
// settings → Languages) reaches every page — the menu, a sign-in page the page
// writer wrote, a public page — and not only the frames that hold a switch.
import { useEffect } from "react";
import { DrawnWords } from "@/sdk/i18n";

export function ViewerTime() {
  useEffect(() => {
    try {
      const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
      const value = encodeURIComponent(`${zone}|${navigator.language || ""}`);
      if (document.cookie.split("; ").includes(`forge-tz=${value}`)) return;
      document.cookie = `forge-tz=${value}; path=/; max-age=31536000; samesite=lax`;
    } catch {
      /* no cookies here — the server falls back to the address's zone */
    }
  }, []);
  return <DrawnWords />;
}
