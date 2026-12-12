async function request(path, options = {}) {
  const response = await fetch(path, { ...options, headers: { "Content-Type": "application/json", ...options.headers } });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try { const body = await response.json(); if (typeof body.detail === "string") message = body.detail; } catch { /* Keep the HTTP status. */ }
    throw new Error(message);
  }
  if (response.status === 204) return null;
  return response.json();
}
const json = (method, body) => ({ method, body: JSON.stringify(body) });
export const directorApi = {
  settings: () => request("/api/llm/settings"),
  saveProvider: (id, provider) => request(`/api/llm/providers/${encodeURIComponent(id)}`, json("PUT", provider)),
  deleteProvider: (id) => request(`/api/llm/providers/${encodeURIComponent(id)}`, { method: "DELETE" }),
  select: (provider_id, model) => request("/api/llm/selection", json("PUT", { provider_id, model })),
  models: (id) => request(`/api/llm/providers/${encodeURIComponent(id)}/models`),
  embeddingStatus: () => request("/api/llm/embedding"),
  setEmbedding: (enabled, runtime_path = null) => request("/api/llm/embedding", json("PUT", { enabled, runtime_path })),
  prepareEmbedding: (signal) => request("/api/llm/embedding/prepare", { method: "POST", signal }),
  annotate: (payload, signal) => request("/api/llm/annotate", { ...json("POST", payload), signal }),
};
