import React, { useCallback, useEffect, useRef, useState } from "react";
import { directorApi } from "./director-api.js";
import { ArrowsClockwise } from "@phosphor-icons/react";
import "./director-controls.css";

export function useDirectorControls() {
  const [providers, setProviders] = useState([]);
  const [embeddingEnabled, setEmbeddingEnabled] = useState(false);
  const [embeddingRuntime, setEmbeddingRuntime] = useState("");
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
      setEmbeddingEnabled(data.embedding_enabled === true);
      setEmbeddingRuntime(data.embedding_runtime_path || "");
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
    providers, providerId, model, models, loading, error, embeddingEnabled, embeddingRuntime,
    setEmbedding: async (enabled, runtimePath = null) => {
      const data = await directorApi.setEmbedding(enabled, runtimePath);
      setEmbeddingEnabled(data.embedding_enabled === true);
      setEmbeddingRuntime(data.embedding_runtime_path || "");
    },
    chooseProvider: (id) => choose({ providerId: id, model: previousModels.current[id] || "" }),
    chooseModel: (value) => choose({ providerId: selection.current.providerId, model: value }),
    refreshModels: () => setRevision((v) => v + 1), refreshSettings,
    saveProvider: async (id, value) => { await directorApi.saveProvider(id, value); await refreshSettings(); setRevision((v) => v + 1); },
    deleteProvider: async (id) => { await queue.current; await directorApi.deleteProvider(id); await refreshSettings(true); setRevision((v) => v + 1); },
  };
}

export function DirectorSelectors({ director }) {
  const { providers, providerId, model, models, loading, error } = director;
  const missingJevKey = providerId === "jev" && !providers.find((p) => p.id === "jev")?.has_api_key;
  return <div className="director-selectors">
    <select aria-label="タグ付与エンジン" title={error || "タグ付与エンジン"} value={providerId} onChange={(e) => director.chooseProvider(e.target.value)}>
      <option value="" disabled>タグ付与エンジン</option>{providers.map((p) => <option value={p.id} key={p.id}>{p.name}</option>)}
    </select>
    <select aria-label="AIモデル" title={error || "AIモデル"} value={model} disabled={!providerId || loading} onChange={(e) => director.chooseModel(e.target.value)}>
      <option value="">{loading ? "モデル取得中…" : "AIモデル"}</option>
      {model && !models.includes(model) && <option value={model}>{model}（一覧にありません）</option>}
      {models.map((item) => <option key={item} value={item}>{item === "default" ? "CLI既定モデル" : item}</option>)}
    </select>
    <button className="director-refresh" type="button" aria-label="AIモデルを再取得" title="AIモデルを再取得" disabled={!providerId || loading} onClick={director.refreshModels}><ArrowsClockwise size={15}/></button>
    {(error || missingJevKey) && <span role="status" className="director-connection" title={error || "設定 → タグ付与エンジン → Jev で API キーを登録してください"}>{missingJevKey ? "Jev APIキー未設定" : "AI未接続"}</span>}
  </div>;
}

function EmbeddingSettings({ director }) {
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [runtime, setRuntime] = useState(director.embeddingRuntime);
  const active = useRef(null);
  const mounted = useRef(false);
  useEffect(() => { setRuntime(director.embeddingRuntime); }, [director.embeddingRuntime]);
  useEffect(() => {
    mounted.current = true;
    const refresh = () => directorApi.embeddingStatus().then((value) => {
      if (mounted.current) setStatus(value);
    }).catch((e) => { if (mounted.current) setError(e.message); });
    refresh();
    const timer = setInterval(refresh, 1200);
    return () => { mounted.current = false; clearInterval(timer); active.current?.abort(); };
  }, []);
  async function prepare() {
    if (active.current) return;
    const request = new AbortController();
    active.current = request;
    setBusy(true); setError("");
    try {
      const value = await directorApi.prepareEmbedding(request.signal);
      if (mounted.current) setStatus(value);
    } catch (e) {
      if (mounted.current && !request.signal.aborted) setError(e.message);
    } finally {
      if (active.current === request) active.current = null;
      if (mounted.current) setBusy(false);
    }
  }
  async function save(enabled, path = null) {
    setError("");
    try { await director.setEmbedding(enabled, path); }
    catch (e) { setError(e.message); }
  }
  const building = status?.state === "building" || busy;
  return <div className="director-embedding">
    <h4>Jev + EmbeddingGemma 2</h4>
    <label className="director-clear-key"><input type="checkbox" checked={director.embeddingEnabled} onChange={e => save(e.target.checked)} />意味検索で候補を補完する（v5専用・任意）</label>
    <p>CPUでテキスト専用の4bitモデルを必要時のみ起動。全タグから最大8件を補完し、Jevが最終選択します。</p>
    <label>llama-server のパス（空欄はPATHから検出）<input value={runtime} onChange={e => setRuntime(e.target.value)} disabled={building}/></label>
    <button type="button" disabled={building || runtime === director.embeddingRuntime} onClick={() => save(director.embeddingEnabled, runtime)}>ランタイム設定を保存</button>
    <p role="status">{status?.ready ? "索引準備済み（" + status.total.toLocaleString() + "件・256次元）" : building ? "索引準備中 " + (status?.done || 0) + " / " + (status?.total || "…") : "索引未準備（Jev単体で動作）"}</p>
    {building && <progress value={status?.done || 0} max={status?.total || 1}/>}
    <div className="director-settings-actions"><button type="button" disabled={building || status?.ready} onClick={prepare}>{status?.done ? "索引の準備を再開" : "索引を準備する"}</button>{busy && <button type="button" onClick={() => active.current?.abort()}>中止</button>}</div>
    {(error || status?.error) && <p role="alert" className="director-error">{error || status.error}</p>}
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
    <h3>タグ付与エンジン</h3>
    <label>接続先<select value={id} onChange={(e) => edit(e.target.value)} disabled={busy}><option value="">新規追加</option>{director.providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
    {cli ? <div className="director-cli-note"><p>インストール済みの {provider.name} を、ログイン済みの認証で単発実行します。URL・APIキーの入力は不要です。</p><p>ツールを無効化し、会話履歴は引き継ぎません。</p><button type="button" onClick={() => { director.chooseProvider(id); director.refreshModels(); }}>モデルを確認する</button></div> : <form onSubmit={save}>
      <label>名前<input required value={name} onChange={(e) => setName(e.target.value)} /></label>
      {provider?.kind === "jev" && <p>Jevは台詞と演技指示をTypeSafeへ送信し、公式辞書から演技タグを2段階で選択します。APIキーが必要です。</p>}
      <label>API URL<input required type="url" readOnly={provider?.kind === "jev"} value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="http://127.0.0.1:8080/v1" /></label>
      <label>APIキー<input type="password" autoComplete="off" value={apiKey} disabled={clearKey} onChange={(e) => setApiKey(e.target.value)} placeholder={provider?.api_key_source === "dotenv" ? ".env から読み込み済み" : provider?.api_key_source === "environment" ? "環境変数から読み込み済み" : provider?.has_api_key ? "設定済み（変更時のみ入力）" : provider?.kind === "jev" ? "必須" : "任意"} /></label>
      {(provider?.has_saved_api_key ?? provider?.has_api_key) && <label className="director-clear-key"><input type="checkbox" checked={clearKey} onChange={(e) => { setClearKey(e.target.checked); setApiKey(""); }} />保存済みキーを削除</label>}
      {error && <p role="alert" className="director-error">{error}</p>}
      <div className="director-settings-actions"><button type="submit" disabled={busy}>保存</button><button type="button" onClick={remove} disabled={busy || !provider}>削除</button><button type="button" onClick={director.refreshModels} disabled={!director.providerId || director.loading}>選択中のモデルを再取得</button></div>
    </form>}
    {provider?.kind === "jev" && <EmbeddingSettings director={director}/>}
  </section>;
}
