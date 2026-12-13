// Accounts from the server's own command line: the only way to make an administrator.
//   npm run accounts -- add <email> "<name>" [--admin]     (asks for the password; or set PROVE_NEW_PASSWORD)
//   npm run accounts -- list
import { createInterface } from "node:readline/promises";

process.env.PROVE_AUTH = "on";
const accounts = await import("../server/accounts.ts");
const [command, email, name, flag] = process.argv.slice(2);

if (command === "add" && email) {
  let password = process.env.PROVE_NEW_PASSWORD ?? "";
  if (!password) {
    const ask = createInterface({ input: process.stdin, output: process.stdout });
    password = await ask.question("Password (at least 10 characters): ");
    ask.close();
  }
  const user = accounts.signUp(email, password, name ?? "", flag === "--admin");
  console.log(`Created ${user.email}${user.admin ? " (administrator)" : ""}.`);
} else if (command === "list") {
  for (const user of accounts.listUsers()) console.log(`${user.email}\t${user.name}${user.admin ? "\t(administrator)" : ""}`);
} else {
  console.log('Usage: npm run accounts -- add <email> "<name>" [--admin]  |  npm run accounts -- list');
  process.exitCode = 1;
}
