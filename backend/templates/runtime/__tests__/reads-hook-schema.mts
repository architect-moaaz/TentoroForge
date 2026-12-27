/** The tables of what-the-application-hides.pg.test.mts, in the real drizzle. */
import { sql } from "drizzle-orm";
import { boolean, customType, integer, jsonb, pgTable, text, timestamp } from "drizzle-orm/pg-core";

const tsvector = customType<{ data: string }>({ dataType: () => "tsvector" });
export const organisations = pgTable("organisations", { id: text("id").primaryKey(), name: text("name"), secret: boolean("secret"), name_search: tsvector("name_search") });
export const jobs = pgTable("jobs", { id: text("id").primaryKey(), title: text("title"), organisationId: text("organisation_id"), city: text("city"),
  confidential: boolean("confidential"), createdAt: timestamp("created_at") });
export const applications = pgTable("applications", { id: text("id").primaryKey().default(sql`gen_random_uuid()::text`), jobId: text("job_id"), candidateId: text("candidate_id"), status: text("status"),
  employer: text("employer"), note: text("note"), score: integer("score"), createdAt: timestamp("created_at"),
  employer_search: tsvector("employer_search"), note_search: tsvector("note_search") });
export const forgeNotifications = pgTable("forge_notifications", { id: text("id").primaryKey(), title: text("title"), message: text("message"),
  userId: text("user_id"), role: text("role"), read: boolean("read"), createdAt: timestamp("created_at") });
export const forgeEvents = pgTable("forge_events", { id: text("id").primaryKey(), type: text("type"), payload: jsonb("payload") });
