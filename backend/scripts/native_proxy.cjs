// One address for both: the phone screens (Metro, 8199) and Gather's own /api (61673).
// A browser only lets the screens call /api on their own origin, so this puts them together.
const http = require("http");
const [, , listen, phone, gather] = process.argv;

// THIS PROCESS MUST NOT DIE. It is the phone app's only address: when it exited, every journey after the first
// failed with "connection refused" at sign-in (taskMate, 2026-11-27). The way it died: a connection dropped AFTER the
// answer had begun, and the error handler then tried to send a status code a second time, which throws. Any such error
// is now noted and the proxy goes on serving.
process.on("uncaughtException", (e) => console.error("proxy error (kept running):", String(e && e.message || e)));
process.on("unhandledRejection", (e) => console.error("proxy rejection (kept running):", String(e)));

http.createServer((req, res) => {
  const to = req.url.startsWith("/api/") || req.url.startsWith("/_next/") ? gather : phone;
  const [host, port] = to.split(":");
  const up = http.request({ host, port, path: req.url, method: req.method, headers: { ...req.headers, host: `${host}:${port}` } },
    (r) => {
      if (!res.headersSent) res.writeHead(r.statusCode, r.headers);
      r.on("error", () => res.destroy());
      r.pipe(res);
    });
  up.on("error", (e) => {
    if (res.headersSent) { res.destroy(); return; }       // the answer had begun: it cannot be turned into a 502 now
    res.writeHead(502); res.end(String(e));
  });
  res.on("close", () => up.destroy());                    // the browser left: stop asking the server
  res.on("error", () => {});
  req.on("error", () => up.destroy());
  req.pipe(up);
// 127.0.0.1 only: bound to every interface, the copy of the app and its /api forward were reachable from the network.
}).listen(Number(listen), "127.0.0.1", () => console.log("one origin on", listen));
