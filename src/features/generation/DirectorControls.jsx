import React, { useCallback, useEffect, useRef, useState } from "react";
import { directorApi } from "./director-api.js";
import { ArrowsClockwise } from "@phosphor-icons/react";
import "./director-controls.css";

export function useDirectorControls() {
  const [providers, setProviders] = useState([]);
  const [providerId, setProviderId] = useState("");
  const [model, setModel] = useState("");
  const [models, setModels] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const alive = useRef(true);
  const selection = useRef({ providerId: "", model: "" });
  const queue = useRef(Promise.resolve());
  const discovery = useRef(0);
  const previousModels = useRef({});

  const refreshSettings = useCallback(async (initial = false) => {
    try {
      const data = await directorApi.settings();
      if (!alive.current) return;
      setProviders(data.providers || []);
      if (initial) {
        const next = { providerId: data.selected_provider || "", model: data.selected_model || "" };
        previousModels.current = { ...(data.selected_models || {}), [next.providerId]: next.model };
        selection.current = next; setProviderId(next.providerId); setModel(next.model);
      }
    } catch (e) { if (alive.current) setError(e.message); }
  }, []);
  useEffect(() => { alive.current = true; refreshSettings(true); return () => { alive.current = false; discovery.current++; }; }, [refreshSettings]);
  const choose = useCallback((next) => {
    previousModels.current[next.providerId] = next.model;
    selection.current = next; setProviderId(next.providerId); setModel(next.model); setError("");
    queue.current = queue.current.catch(() => {}).then(() => directorApi.select(next.providerId, next.model)).catch((e) => {
      if (alive.current && selection.current === next) setError(`選択を保存できませんでした: ${e.message}`);
    });
  }, []);
  useEffect(() => {
    const current = ++discovery.current;
    if (!providerId) { setModels([]); setLoading(false); return; }
    setModels([]); setLoading(true); setError("");
    directorApi.models(providerId).then((data) => {
      if (!alive.current || current !== discovery.current) return;
      const found = data.models || [];
      setModels(found);
      if (found.length && !found.includes(selection.current.model)) {
        choose({ providerId, model: found[0] });
      }
    }).catch((e) => { if (alive.current && current === discovery.current) setError(e.message); })
      .finally(() => { if (alive.current && current === discovery.current) setLoading(false); });
  }, [providerId, revision, choose]);
  return {
    providers, providerId, model, models, loading, error,
    chooseProvider: (id) => choose({ providerId: id, model: previousModels.current[id] || "" }),
    chooseModel: (value) => choose({ providerId: selection.current.providerId, model: value }),
    refreshModels: () => setRevision((v) => v + 1), refreshSettings,
    saveProvider: async (id, value) => { await directorApi.saveProvider(id, value); await refreshSettings(); setRevision((v) => v + 1); },
    deleteProvider: async (id) => { await queue.current; await directorApi.deleteProvider(id); await refreshSettings(true); setRevision((v) => v + 1); },
  };
}

export function DirectorSelectors({ director }) {
  const { providers, providerId, model, models, loading, error } = director;
  return <div className="director-selectors">
    <select aria-label="LLMプロバイダー" title={error || "LLMプロバイダー"} value={providerId} onChange={(e) => director.chooseProvider(e.target.value)}>
      <option value="" disabled>LLMプロバイダー</option>{providers.map((p) => <option value={p.id} key={p.id}>{p.name}</option>)}
    </select>
    <select aria-label="LLMモデル" title={error || "LLMモデル"} value={model} disabled={!providerId || loading} onChange={(e) => director.chooseModel(e.target.value)}>
      <option value="">{loading ? "モデル取得中…" : "LLMモデル"}</option>
      {model && !models.includes(model) && <option value={model}>{model}（一覧にありません）</option>}
      {models.map((item) => <option key={item} value={item}>{item === "default" ? "CLI既定モデル" : item}</option>)}
    </select>
    <button className="director-refresh" type="button" aria-label="LLMモデルを再取得" title="LLMモデルを再取得" disabled={!providerId || loading} onClick={director.refreshModels}><ArrowsClockwise size={15}/></button>
    {error && <span role="status" className="director-connection" title={error}>LLM未接続</span>}
  </div>;
}

export function DirectorSettings({ director }) {
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [clearKey, setClearKey] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const provider = director.providers.find((p) => p.id === id);
  const cli = ["codex", "claude", "grok"].includes(provider?.kind);
  function edit(value) {
    const entry = director.providers.find((p) => p.id === value);
    setId(value); setName(entry?.name || ""); setBaseUrl(entry?.base_url || ""); setApiKey(""); setClearKey(false); setError("");
  }
  async function save(event) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      const target = id || globalThis.crypto.randomUUID();
      const value = { name: name.trim(), base_url: baseUrl.trim() };
      if (clearKey) value.api_key = ""; else if (apiKey) value.api_key = apiKey;
      await director.saveProvider(target, value); setId(target); setApiKey(""); setClearKey(false);
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  }
  async function remove() {
    if (!provider || !window.confirm(`「${provider.name}」を削除しますか？`)) return;
    setBusy(true); setError("");
    try { await director.deleteProvider(id); edit(""); } catch (e) { setError(e.message); } finally { setBusy(false); }
  }
  return <section className="director-settings">
    <h3>LLMプロバイダー</h3>
    <label>接続先<select value={id} onChange={(e) => edit(e.target.value)} disabled={busy}><option value="">新規追加</option>{director.providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
    {cli ? <div className="director-cli-note"><p>インストール済みの {provider.name} を、ログイン済みの認証で単発実行します。URL・APIキーの入力は不要です。</p><p>ツールを無効化し、会話履歴は引き継ぎません。</p><button type="button" onClick={() => { director.chooseProvider(id); director.refreshModels(); }}>モデルを確認する</button></div> : <form onSubmit={save}>
      <label>名前<input required value={name} onChange={(e) => setName(e.target.value)} /></label>
      <label>API URL<input required type="url" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="http://127.0.0.1:8080/v1" /></label>
      <label>APIキー<input type="password" autoComplete="off" value={apiKey} disabled={clearKey} onChange={(e) => setApiKey(e.target.value)} placeholder={provider?.api_key_source === "dotenv" ? ".env から読み込み済み" : provider?.api_key_source === "environment" ? "環境変数から読み込み済み" : provider?.has_api_key ? "設定済み（変更時のみ入力）" : "任意"} /></label>
      {(provider?.has_saved_api_key ?? provider?.has_api_key) && <label className="director-clear-key"><input type="checkbox" checked={clearKey} onChange={(e) => { setClearKey(e.target.checked); setApiKey(""); }} />保存済みキーを削除</label>}
      {error && <p role="alert" className="director-error">{error}</p>}
      <div className="director-settings-actions"><button type="submit" disabled={busy}>保存</button><button type="button" onClick={remove} disabled={busy || !provider}>削除</button><button type="button" onClick={director.refreshModels} disabled={!director.providerId || director.loading}>選択中のモデルを再取得</button></div>
    </form>}
  </section>;
}
