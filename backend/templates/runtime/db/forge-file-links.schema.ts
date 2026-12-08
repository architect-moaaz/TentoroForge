import { pgTable, uuid, text, timestamp } from "drizzle-orm/pg-core";

/**
 * Which record's entity a stored file belongs to, when the one who stored it
 * said so (an upload naming its entity, a generated document naming the
 * record it is for). The file routes ask the application's own `mayUse` about
 * THAT entity; a file with no link is asked about as the platform's `files`.
 * A table of its own, so `forge_files` keeps its columns. Emitted by the Forge
 * runtime — do not remove.
 */
export const forgeFileLinks = pgTable("forge_file_links", {
  fileId: uuid("file_id").primaryKey(),
  entity: text("entity").notNull(),
  field: text("field"),
  createdAt: timestamp("created_at").defaultNow(),
});
