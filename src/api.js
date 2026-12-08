async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      ...(options.body instanceof FormData || options.body instanceof Blob ? {} : { "Content-Type": "application/json" }),
      ...(options.headers || {}),
    },
  });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const payload = await response.json();
      if (typeof payload.detail === "string") message = payload.detail;
      if (Array.isArray(payload.detail)) {
        const details = payload.detail.map((detail) => {
          if (typeof detail?.msg !== "string") return null;
          const location = Array.isArray(detail.loc)
            ? detail.loc.filter((field) => field !== "body").join(".")
            : "";
          return location ? `${location}: ${detail.msg}` : detail.msg;
        }).filter(Boolean);
        if (details.length) message = details.join("\n");
      }
    } catch {
      // Keep the HTTP status when the response is not JSON.
    }
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return response;
}

export function exportFilename(disposition) {
  const extended = disposition.match(/(?:^|;)\s*filename\*=UTF-8'[^']*'([^;]+)/i);
  if (extended) {
    try {
      return decodeURIComponent(extended[1].trim());
    } catch {
      // Use the plain filename if the UTF-8 parameter could not be decoded.
    }
  }
  const plain = disposition.match(/(?:^|;)\s*filename=(?:"([^"]+)"|([^;]+))/i);
  return plain?.[1] || plain?.[2]?.trim() || "irodori-production.zip";
}

function encodeJsonHeader(payload) {
  const bytes = new TextEncoder().encode(JSON.stringify(payload));
  let binary = "";
  for (let index = 0; index < bytes.length; index += 0x4000) {
    binary += String.fromCharCode(...bytes.subarray(index, index + 0x4000));
  }
  return btoa(binary);
}

export const api = {
  bootstrap: () => request("/api/bootstrap").then((response) => response.json()),
  refreshAssets: () => request("/api/assets/refresh", { method: "POST" }).then((response) => response.json()),
  tagLlmConfig: () => request("/api/irodori-v5/tags/config").then(r=>r.json()),
  tagLlmModels: (base_url) => request("/api/irodori-v5/tags/models", {method:"POST",body:JSON.stringify({base_url})}).then(r=>r.json()),
  annotateTags: (payload) => request("/api/irodori-v5/tags/annotate",{method:"POST",body:JSON.stringify(payload)}).then(r=>r.json()),
  voiceProfiles: () => request("/api/voice-profiles").then((response) => response.json()),
  saveVoiceProfile: (payload) => request("/api/voice-profiles", { method: "POST", body: JSON.stringify(payload) }).then((response) => response.json()),
  deleteVoiceProfile: (id) => request(`/api/voice-profiles/${encodeURIComponent(id)}`, { method: "DELETE" }).then((response) => response.json()),
  setVoiceThumbnail: (id, sourcePath) => request(`/api/voice-profiles/${encodeURIComponent(id)}/thumbnail`, { method: "POST", body: JSON.stringify({ source_path: sourcePath }) }).then((response) => response.json()),
  clearVoiceThumbnail: (id) => request(`/api/voice-profiles/${encodeURIComponent(id)}/thumbnail`, { method: "DELETE" }).then((response) => response.json()),
  modelStatus: () => request("/api/model/status").then((response) => response.json()),
  loadModel: (payload) => request("/api/model/load", { method: "POST", body: JSON.stringify(payload) }).then((response) => response.json()),
  unloadModel: () => request("/api/model/unload", { method: "POST" }).then((response) => response.json()),
  studioConfig: () => request("/api/studio/config").then((response) => response.json()),
  updateStudioConfig: (payload) => request("/api/studio/config", { method: "POST", body: JSON.stringify(payload) }).then((response) => response.json()),
  backendStatus: () => request("/api/backend/status").then((response) => response.json()),
  installBackend: (payload = {}) => request("/api/backend/install", { method: "POST", body: JSON.stringify(payload) }).then((response) => response.json()),
  repairBackend: () => request("/api/backend/repair", { method: "POST" }).then((response) => response.json()),
  updateBackend: (payload = {}) => request("/api/backend/update", { method: "POST", body: JSON.stringify(payload) }).then((response) => response.json()),
  checkBackendUpdates: () => request("/api/backend/check-updates", { method: "POST" }).then((response) => response.json()),
  validateExternalBackendPath: (path) => request("/api/backend/validate-external-path", { method: "POST", body: JSON.stringify({ path }) }).then((response) => response.json()),
  applyExternalBackendPath: (path) => request("/api/backend/apply-external-path", { method: "POST", body: JSON.stringify({ path }) }).then((response) => response.json()),
  diagnostics: () => request("/api/diagnostics").then((response) => response.json()),
  synthesize: (payload) => request("/api/synthesis", { method: "POST", body: JSON.stringify(payload) }).then((response) => response.json()),
  synthesisPlan: (text, readings) => request("/api/synthesis/plan", { method: "POST", body: JSON.stringify({ text, readings }) }).then((response) => response.json()),
  detectAnnotations: (text, options = {}) => request("/api/annotations/detect", {
    method: "POST",
    body: JSON.stringify({ text, ...options }),
  }).then((response) => response.json()),
  readerAuthStatus: () => request("/reader-api/v1/auth/status").then((response) => response.json()),
  rotateReaderToken: (currentToken = null) => request("/api/reader-auth/provision", {
    method: "POST",
    body: JSON.stringify(currentToken ? { current_token: currentToken } : {}),
  }).then((response) => response.json()),
  synthesizeVoiceProfile: (profileId, payload) => request(`/api/voice-profiles/${encodeURIComponent(profileId)}/synthesis`, { method: "POST", body: JSON.stringify(payload) }).then((response) => response.json()),
  listModels: () => request("/api/models").then((response) => response.json()),
  models: () => request("/api/models").then((response) => response.json()),
  job: (id, signal) => request(`/api/jobs/${id}`, { signal }).then((response) => response.json()),
  jobs: () => request("/api/jobs").then((response) => response.json()),
  cancelJob: (id, signal) => request(`/api/jobs/${id}/cancel`, { method: "POST", signal }).then((response) => response.json()),
  cancelAll: () => request("/api/jobs/cancel-all", { method: "POST" }).then((response) => response.json()),
  releaseAudio: (audioFiles) => request("/api/audio/release", {
    method: "POST",
    body: JSON.stringify({ audio_files: audioFiles }),
  }).then((response) => response.json()),
  createProject: (name, project) => request("/api/projects/create", { method: "POST", body: JSON.stringify({ name, project }) }).then((response) => response.json()),
  saveProject: (name, project) => request("/api/projects/save", { method: "POST", body: JSON.stringify({ name, project }) }).then((response) => response.json()),
  renameProject: (name, nextName) => request(`/api/projects/${encodeURIComponent(name)}/rename`, { method: "POST", body: JSON.stringify({ name: nextName }) }).then((response) => response.json()),
  projects: () => request("/api/projects").then((response) => response.json()),
  loadProject: (name) => request(`/api/projects/${encodeURIComponent(name)}`).then((response) => response.json()),
  deleteProject: (name) => request(`/api/projects/${encodeURIComponent(name)}`, { method: "DELETE" }).then((response) => response.json()),
  recordingDatasets: () => request("/api/recording-datasets").then((response) => response.json()),
  createRecordingDataset: (name) => request("/api/recording-datasets", { method: "POST", body: JSON.stringify({ name }) }).then((response) => response.json()),
  recordingDataset: (id, { corpusOnly = false } = {}) => request(`/api/recording-datasets/${encodeURIComponent(id)}${corpusOnly ? "?corpus_only=true" : ""}`).then((response) => response.json()),
  renameRecordingDataset: (id, name) => request(`/api/recording-datasets/${encodeURIComponent(id)}/rename`, { method: "POST", body: JSON.stringify({ name }) }).then((response) => response.json()),
  saveDatasetRecording: (datasetId, promptId, blob, metadata) => request(`/api/recording-datasets/${encodeURIComponent(datasetId)}/recordings/${encodeURIComponent(promptId)}`, {
    method: "POST",
    body: blob,
    headers: {
      "Content-Type": "audio/wav",
      "X-Irodori-Recording-Metadata": encodeJsonHeader(metadata),
    },
  }).then((response) => response.json()),
  reviewDatasetRecording: (datasetId, promptId, payload) => request(`/api/recording-datasets/${encodeURIComponent(datasetId)}/recordings/${encodeURIComponent(promptId)}/review`, {
    method: "POST",
    body: JSON.stringify(payload),
  }).then((response) => response.json()),
  deleteRecordingDataset: (id) => request(`/api/recording-datasets/${encodeURIComponent(id)}`, { method: "DELETE" }).then((response) => response.json()),
  audioImportJobs: () => request("/api/audio-import-jobs").then((response) => response.json()),
  createAudioImportJob: (payload) => request("/api/audio-import-jobs", { method: "POST", body: JSON.stringify(payload) }).then((response) => response.json()),
  audioImportJob: (id) => request(`/api/audio-import-jobs/${encodeURIComponent(id)}`).then((response) => response.json()),
  cancelAudioImportJob: (id) => request(`/api/audio-import-jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" }).then((response) => response.json()),
  resumeAudioImportJob: (id) => request(`/api/audio-import-jobs/${encodeURIComponent(id)}/resume`, { method: "POST" }).then((response) => response.json()),
  deleteAudioImportJob: (id) => request(`/api/audio-import-jobs/${encodeURIComponent(id)}`, { method: "DELETE" }).then((response) => response.json()),
  trainingJobs: () => request("/api/training-jobs").then((response) => response.json()),
  trainedModels: () => request("/api/trained-models").then((response) => response.json()),
  renameTrainedModel: (id, name) => request(`/api/trained-models/${encodeURIComponent(id)}/rename`, { method: "POST", body: JSON.stringify({ name }) }).then((response) => response.json()),
  deleteTrainedModel: (id) => request(`/api/trained-models/${encodeURIComponent(id)}`, { method: "DELETE" }).then((response) => response.json()),
  createTrainingJob: (payload) => request("/api/training-jobs", { method: "POST", body: JSON.stringify(payload) }).then((response) => response.json()),
  trainingJob: (id) => request(`/api/training-jobs/${encodeURIComponent(id)}`).then((response) => response.json()),
  cancelTrainingJob: (id) => request(`/api/training-jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" }).then((response) => response.json()),
  resumeTrainingJob: (id, overwriteExisting = false) => request(`/api/training-jobs/${encodeURIComponent(id)}/resume`, {
    method: "POST",
    body: JSON.stringify({ overwrite_existing: overwriteExisting }),
  }).then((response) => response.json()),
  deleteTrainingJob: (id) => request(`/api/training-jobs/${encodeURIComponent(id)}`, { method: "DELETE" }).then((response) => response.json()),
  dialog: (kind, multiple = false) => request("/api/dialog", { method: "POST", body: JSON.stringify({ kind, multiple }) }).then((response) => response.json()),
  exportProject: async (payload) => {
    const response = await request("/api/export", { method: "POST", body: JSON.stringify(payload) });
    const disposition = response.headers.get("content-disposition") || "";
    return { blob: await response.blob(), filename: exportFilename(disposition) };
  },
};

export const audioUrl = (audioFile) => `/api/audio/${encodeURIComponent(audioFile)}`;
export const datasetRecordingUrl = (datasetId, promptId) => `/api/recording-datasets/${encodeURIComponent(datasetId)}/audio/${encodeURIComponent(promptId)}`;
