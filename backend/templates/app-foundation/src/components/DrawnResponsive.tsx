"use client";
// A screen the design draws for a phone and for a desktop is one page: it
// shows the phone drawing on a phone. One question, asked the same way by the
// page and by the frame around it.
//
// THE FIRST ANSWER IS THE SERVER'S. It was always "not a phone" until the page
// had mounted, so a phone was drawn the desktop frame first and the phone
// drawing after: the drawn shell swapped its frame for the bare phone page,
// which REMOUNTED the page. A page whose load redirects (`redirect()` under a
// loading.tsx) then raised its redirect a second time into a router already
// leaving the page, and Next's Router threw React #310 on every such phone
// load (DITANS, 2026-12-10). The layout now says what it knows (`PhoneFirst`):
// the width this browser last measured (the `forge-phone` cookie written
// below), else a phone's user agent. The server's drawing, the first client
// drawing and the measured one agree, and nothing is mounted twice.
import * as React from "react";

const PHONE = "(max-width: 767px)";
const COOKIE = "forge-phone";

const FirstAnswer = React.createContext(false);

/** What the server took this browser to be, for the first drawing. */
export function PhoneFirst({ phone, children }: { phone: boolean; children?: React.ReactNode }) {
  return <FirstAnswer.Provider value={phone}>{children}</FirstAnswer.Provider>;
}

export function useIsPhone(): boolean {
  const first = React.useContext(FirstAnswer);
  const [phone, setPhone] = React.useState(first);
  React.useEffect(() => {
    const query = window.matchMedia(PHONE);
    const update = () => {
      setPhone(query.matches);
      // Remembered for the next page the server draws.
      const value = query.matches ? "1" : "0";
      if (!document.cookie.split("; ").includes(`${COOKIE}=${value}`)) {
        document.cookie = `${COOKIE}=${value}; path=/; max-age=31536000; samesite=lax`;
      }
    };
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return phone;
}
