// A second API on port 8601 with a throwaway accounts database, for trying sign-in without touching the real one.
import { tmpdir } from "node:os";
import path from "node:path";

process.env.PORT = process.env.PORT || "8601";
process.env.PROVE_DB = process.env.PROVE_DB || path.join(tmpdir(), "prove-accounts-preview.sqlite");
process.env.PROVE_AUTH = "on";
await import("../server/api.ts");
