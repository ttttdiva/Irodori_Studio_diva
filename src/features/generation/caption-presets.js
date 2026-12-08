import { useCallback, useEffect, useRef, useState } from "react";

const emptyCollection = () => ({ revision: 0, defaultPresetId: null, presets: [] });

async function request(profileId, options = {}) {
  const response = await fetch(`/api/voice-profiles/${encodeURIComponent(profileId)}/caption-presets`, {
    ...options, headers: { "Content-Type": "application/json" },
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error((typeof payload.detail === "string" ? payload.detail : "") || `HTTP ${response.status}`);
  }
  return response.json();
}

export function applyCaptionPreset(preset) {
  if (!preset) return {};
  const baseline = { caption: preset.caption ?? "" };
  if (preset.voiceCaption != null) baseline.voiceCaption = preset.voiceCaption;
  return { ...baseline, captionOverride: true, captionPresetId: preset.id, captionPresetBaseline: baseline };
}

export function captionPresetModified(line) {
  const baseline = line?.captionPresetBaseline;
  return Boolean(baseline && Object.entries(baseline).some(([key, value]) => (line[key] ?? "") !== value));
}

// Load each registered voice once at workspace level, so line rendering and new
// line creation can synchronously consult the same template collection.
export function useCaptionPresetLibraries(profileIds) {
  const ids = [...new Set(profileIds.filter(Boolean))].sort();
  const key = JSON.stringify(ids);
  const [states, setStates] = useState({});
  const statesRef = useRef(states);
  const requests = useRef(new Map());
  const idsRef = useRef(ids);
  idsRef.current = ids;
  const patch = useCallback((id, value) => {
    if (!idsRef.current.includes(id)) return;
    const next = { ...statesRef.current, [id]: { ...(statesRef.current[id] || {}), ...value } };
    statesRef.current = next;
    setStates(next);
  }, []);
  const refresh = useCallback(async (id) => {
    const token = {};
    requests.current.set(id, token);
    patch(id, { loading: true });
    try {
      const collection = await request(id);
      if (requests.current.get(id) === token) patch(id, { ...collection, loading: false, error: "" });
    } catch (err) {
      if (requests.current.get(id) === token) patch(id, { loading: false, error: err.message });
    }
  }, [patch]);
  useEffect(() => {
    const active = new Set(JSON.parse(key));
    const retained = Object.fromEntries(Object.entries(statesRef.current).filter(([id]) => active.has(id)));
    if (Object.keys(retained).length !== Object.keys(statesRef.current).length) {
      for (const id of requests.current.keys()) if (!active.has(id)) requests.current.delete(id);
      statesRef.current = retained;
      setStates(retained);
    }
    for (const id of active) {
      if (!statesRef.current[id]) {
        patch(id, { ...emptyCollection(), loading: true, error: "" });
        refresh(id);
      }
    }
  }, [key, patch, refresh]);
  const libraries = {};
  for (const id of ids) {
    const state = states[id] || { ...emptyCollection(), loading: true, error: "" };
    const update = async (transform) => {
      const existing = statesRef.current[id];
      if (!existing || existing.loading || existing.error) throw new Error("プリセットを再読み込みしてください");
      const token = {};
      requests.current.set(id, token);
      patch(id, { loading: true });
      try {
        const next = transform(existing);
        const result = await request(id, { method: "PUT", body: JSON.stringify(next) });
        if (requests.current.get(id) === token) patch(id, { ...result, loading: false, error: "" });
        return result;
      } catch (err) {
        if (requests.current.get(id) === token) patch(id, { loading: false, error: err.message });
        throw err;
      }
    };
    libraries[id] = {
      ...state, available: true, refresh: () => refresh(id),
      save: (preset) => update((s) => ({ ...s, presets: s.presets.some((p) => p.id === preset.id) ? s.presets.map((p) => p.id === preset.id ? preset : p) : [...s.presets, preset] })),
      remove: (presetId) => update((s) => ({ ...s, presets: s.presets.filter((p) => p.id !== presetId), defaultPresetId: s.defaultPresetId === presetId ? null : s.defaultPresetId })),
      setDefault: (presetId) => update((s) => ({ ...s, defaultPresetId: presetId })),
      reorder: (presets) => update((s) => ({ ...s, presets })),
    };
  }
  return libraries;
}

export const unavailableCaptionPresetLibrary = {
  ...emptyCollection(), available: false, loading: false, error: "",
};
