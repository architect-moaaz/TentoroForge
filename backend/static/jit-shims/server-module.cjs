// A server-only module (the database and its tables, the session, Next's request
// helpers) inside a browser preview. A page's load may import any of its names
// (`db`, a table, `cookies`); CommonJS, so every named import resolves. The
// preview's data comes from the sample server, never from here.
const stand = require("./node-builtin.cjs");

module.exports = {
  default: stand,
  auth: async () => null,
  cookies: () => ({ get: () => undefined, getAll: () => [] }),
  headers: () => new Map(),
};
