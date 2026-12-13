/** Checks what the New paper form sends and turns it into engine arguments. */
export interface Submission {
  idea: string;
  log: string;
  venue: string;
  cutoff: string;
  pageLimit: number;
  quick: boolean;
  fast: boolean; // every section at once, no review loop; polished afterwards
  plotting: boolean;
  email: string;
  model: string;
}

export class InputError extends Error {
  statusCode = 400;
}

export const DATA_FILE = /\.(csv|tsv|xlsx|json|parquet)$/i;
export const MAX_DATA_FILES = 10;

export function parseSubmission(fields: Record<string, string>, venues: string[], hasTemplate: boolean, hasData = false): Submission {
  const value = (name: string) => (fields[name] ?? "").trim();
  const submission: Submission = {
    idea: value("idea"),
    log: value("log"),
    venue: value("venue"),
    cutoff: value("cutoff"),
    pageLimit: Number(value("pageLimit") || 0),
    quick: value("depth") ? value("depth") !== "full" : value("quick") !== "false",
    fast: value("depth") === "fast",
    plotting: value("plotting") === "true",
    email: value("email"),
    model: value("model"),
  };
  if (!submission.idea) throw new InputError("Add your idea and method notes.");
  if (!submission.log && !hasData) throw new InputError("Add your experiment results, or upload your data files.");
  if (submission.venue === "custom") {
    if (!hasTemplate) throw new InputError("Choose your template zip.");
  } else if (!venues.includes(submission.venue)) throw new InputError("Pick a venue.");
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(submission.cutoff)) throw new InputError("Set the literature cutoff month.");
  if (!Number.isInteger(submission.pageLimit) || submission.pageLimit < 0 || submission.pageLimit > 100)
    throw new InputError("The page limit must be a whole number from 0 to 100.");
  if (submission.email && !/^[^\s@-][^\s@]*@[^\s@]+\.[^\s@]+$/.test(submission.email))
    throw new InputError("That email address does not look right.");
  if (submission.model && !/^[A-Za-z][\w:./-]{0,80}$/.test(submission.model))
    throw new InputError("A model is written like gemini:gemini-3.8-flash.");
  return submission;
}

export function engineArgs(s: Submission, runDir: string, templateDir: string): string[] {
  const args = [
    "--raw_materials_dir", `${runDir}/raw_materials`,
    "--output_dir", runDir,
    "--latex_template_dir", templateDir,
    "--research_cutoff", s.cutoff,
    "--use_plotting", s.plotting ? "True" : "False",
    "--page_limit", String(s.pageLimit),
  ];
  if (s.quick) args.push("--quick");
  if (s.fast) args.push("--fast");
  if (s.model) args.push("--writer_model_name", s.model);
  return args;
}
