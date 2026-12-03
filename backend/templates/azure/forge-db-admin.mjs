// THE APP'S OWN LOGIN TO ITS OWN DATABASE, made as the server's administrator
// by the database step (forge-db.sh) — a job before an Azure publish, a
// one-off service under Docker Compose, an init container on Kubernetes. The
// app never holds the administrator's password: it signs in as this role,
// which owns its database and nothing else on the server. Platform-owned
// (services.deploy.azure_provider, services.deploy.self_host).
import { writeFileSync } from "node:fs";
import postgres from "postgres";

const adminUrl = process.env.FORGE_ADMIN_DATABASE_URL;
const dbName = process.env.FORGE_DB_NAME;
const role = process.env.FORGE_DB_ROLE;
const password = process.env.FORGE_DB_PASSWORD;
if (!adminUrl || !dbName || !role || !password) {
  console.error("[forge-db] the job is missing its database settings");
  process.exit(2);
}
const ident = (s) => '"' + String(s).replace(/"/g, '""') + '"';
const literal = (s) => "'" + String(s).replace(/'/g, "''") + "'";
// A managed server (Azure, RDS, Cloud SQL) takes TLS; a database beside the app
// (Compose, a StatefulSet) usually does not: FORGE_DB_SSL=disable says so.
const ssl = process.env.FORGE_DB_SSL === "disable" ? false : "require";

const admin = postgres(adminUrl, { ssl, max: 1, prepare: false, onnotice: () => {} });
try {
  // THE DATABASE ITSELF, when nothing made it yet (Azure makes it beforehand;
  // a self-hosted server starts with none).
  const exists = await admin`SELECT 1 FROM pg_database WHERE datname = ${dbName}`;
  if (!exists.length) {
    await admin.unsafe(`CREATE DATABASE ${ident(dbName)}`);
    console.log(`[forge-db] made the database ${dbName}`);
  }
  const found = await admin`SELECT 1 FROM pg_roles WHERE rolname = ${role}`;
  await admin.unsafe(`${found.length ? "ALTER" : "CREATE"} ROLE ${ident(role)} WITH LOGIN PASSWORD ${literal(password)}`);
  // Handing the database over needs the administrator able to act as the role
  // (PostgreSQL 16 asks for SET; earlier versions take plain membership).
  try {
    await admin.unsafe(`GRANT ${ident(role)} TO CURRENT_USER WITH SET TRUE`);
  } catch {
    await admin.unsafe(`GRANT ${ident(role)} TO CURRENT_USER`).catch(() => {});
  }
  await admin.unsafe(`ALTER DATABASE ${ident(dbName)} OWNER TO ${ident(role)}`);
  await admin.unsafe(`REVOKE CONNECT ON DATABASE ${ident(dbName)} FROM PUBLIC`);
} finally {
  await admin.end();
}

const inside = new URL(adminUrl);
inside.pathname = "/" + dbName;
const db = postgres(inside.toString(), { ssl, max: 1, prepare: false, onnotice: () => {} });
try {
  // A DATABASE THAT ALREADY HOLDS THE APP is migrated in place, never reset or
  // seeded over: forge-db.sh reads this mark (FORGE_KEEP_DB_STATE).
  const held = await db`SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' LIMIT 1`;
  if (held.length) writeFileSync("/tmp/forge-db-kept", "1");
  // PostgreSQL 15+ gives `public` to the database's owner already; earlier ones need it said.
  await db.unsafe(`ALTER SCHEMA public OWNER TO ${ident(role)}`).catch(() => {});
  // pgvector, in a schema of its own: on Azure only the administrator may
  // create an extension, and the app's first publish drops and remakes `public`.
  try {
    await db.unsafe(`CREATE SCHEMA IF NOT EXISTS forge_ext`);
    await db.unsafe(`CREATE EXTENSION IF NOT EXISTS vector SCHEMA forge_ext`);
    await db.unsafe(`GRANT USAGE ON SCHEMA forge_ext TO ${ident(role)}`);
  } catch (e) {
    console.warn(`[forge-db] pgvector is not available here (${e.message}); only image search needs it`);
  }
  await db.unsafe(`ALTER ROLE ${ident(role)} IN DATABASE ${ident(dbName)} SET search_path = public, forge_ext`);
} finally {
  await db.end();
}
console.log(`[forge-db] ${role} owns ${dbName}`);
