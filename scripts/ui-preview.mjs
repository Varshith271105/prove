// The API on port 8602 with sign-in off and a throwaway accounts database: for looking at the interface with the
// papers already in outputs/, without creating any account.
import { tmpdir } from "node:os";
import path from "node:path";

process.env.PORT = process.env.PORT || "8602";
process.env.PROVE_DB = process.env.PROVE_DB || path.join(tmpdir(), "prove-ui-preview.sqlite");
process.env.PROVE_AUTH = "off";
await import("../server/api.ts");
