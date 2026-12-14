/** The person's own API keys, kept only in this browser (localStorage) and sent with each request to the Prove server,
 * which uses them for that person's work and never stores them (server/userkeys.ts). */
export const KEY_FIELDS = [
  { name: "GEMINI_API_KEY", label: "Google Gemini", help: "Free key at aistudio.google.com/apikey", url: "https://aistudio.google.com/apikey", model: true },
  { name: "GROQ_API_KEY", label: "Groq", help: "Free key at console.groq.com/keys", url: "https://console.groq.com/keys", model: true },
  { name: "ANTHROPIC_API_KEY", label: "Anthropic (Claude)", help: "Paid key from console.anthropic.com", url: "https://console.anthropic.com/", model: true },
  { name: "OPENAI_API_KEY", label: "OpenAI", help: "Paid key from platform.openai.com", url: "https://platform.openai.com/api-keys", model: true },
  { name: "OPENROUTER_API_KEY", label: "OpenRouter", help: "Key from openrouter.ai", url: "https://openrouter.ai/keys", model: true },
  { name: "SEMANTIC_SCHOLAR_API_KEY", label: "Semantic Scholar", help: "Free and strongly recommended: without it, plagiarism checks are slow and often inconclusive", url: "https://www.semanticscholar.org/product/api", model: false },
  { name: "TAVILY_API_KEY", label: "Tavily web search", help: "Free tier, optional: lets the plagiarism check search the open web (blogs, course notes, copied pages)", url: "https://app.tavily.com/", model: false },
  { name: "OPENALEX_API_KEY", label: "OpenAlex", help: "Free, optional: higher daily limit for the journal finder", url: "https://openalex.org/", model: false },
] as const;

export type Keys = Partial<Record<(typeof KEY_FIELDS)[number]["name"], string>>;
const STORE = "prove:keys";

export function loadKeys(): Keys {
  try {
    return JSON.parse(localStorage.getItem(STORE) ?? "{}") as Keys;
  } catch {
    return {};
  }
}

export function saveKeys(keys: Keys) {
  const clean = Object.fromEntries(Object.entries(keys).map(([k, v]) => [k, (v ?? "").trim()]).filter(([, v]) => v));
  if (Object.keys(clean).length) localStorage.setItem(STORE, JSON.stringify(clean));
  else localStorage.removeItem(STORE);
  window.dispatchEvent(new Event("prove:keys"));
}

export const hasModelKey = (keys = loadKeys()) => KEY_FIELDS.some((f) => f.model && keys[f.name]);

/** The request header carrying the keys, or nothing when none are saved. */
export function keyHeader(): Record<string, string> {
  const keys = loadKeys();
  return Object.keys(keys).length ? { "X-Prove-Keys": btoa(JSON.stringify(keys)) } : {};
}
