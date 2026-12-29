// A copy of an app sends nothing out (services/learning/proof.CopyRunner).
//
// Loaded with `--require` into every Node process of a copy: its dev server,
// the workers Next starts, any process those start (NODE_OPTIONS is inherited).
// The copy runs with the app's own settings, real keys included, and on a copy
// of its data, real addresses included, so email, push, payments, messaging and
// connected systems would all be reached for real. Every connection is refused
// except to this machine and to the copy's database. fetch, http(s), SMTP and
// every SDK open their connections through `net.Socket.prototype.connect`.
'use strict';
const net = require('net');

// This machine, on any port (the copy's own server, its build, the browser that opens its pages), and the
// copy's database on its own port only.
const LOOPBACK = new Set(['localhost', '127.0.0.1', '::1', '0.0.0.0', '::', '::ffff:127.0.0.1']);
const allowed = []; // [host, port]
for (const value of [process.env.DATABASE_URL, ...(process.env.FORGE_COPY_ALLOW || '').split(',')]) {
  if (!value || !value.trim()) continue;
  try {
    const u = new URL(value.includes('://') ? value.trim() : `tcp://${value.trim()}`);
    allowed.push([u.hostname.replace(/^\[|\]$/g, '').toLowerCase(), Number(u.port) || 5432]);
  } catch (_) { /* not an address */ }
}

function target(args) {
  let first = args[0];
  if (Array.isArray(first)) first = first[0]; // net.connect() hands its parsed arguments on as one array
  if (first && typeof first === 'object') {
    if (first.path) return null; // a local socket file
    return [String(first.host || first.hostname || 'localhost'), Number(first.port)];
  }
  if (typeof first === 'string' && !/^\d+$/.test(first)) return null; // a local socket file
  return [typeof args[1] === 'string' ? args[1] : 'localhost', Number(first)];
}

function permitted([host, port]) {
  const h = host.replace(/^\[|\]$/g, '').toLowerCase();
  if (LOOPBACK.has(h) || /^127\./.test(h) || h.endsWith('.localhost')) return true;
  return allowed.some(([ah, ap]) => ah === h && ap === port);
}

const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function forgeCopyConnect(...args) {
  const to = target(args);
  if (to === null || permitted(to)) return connect.apply(this, args);
  const host = `${to[0]}:${to[1]}`;
  const err = new Error(`[forge-copy] held an outgoing connection to ${host} - a copy of the app sends nothing out`);
  err.code = 'ECONNREFUSED';
  try { process.stderr.write(`${err.message}\n`); } catch (_) { /* no stderr */ }
  process.nextTick(() => this.destroy(err));
  return this;
};
