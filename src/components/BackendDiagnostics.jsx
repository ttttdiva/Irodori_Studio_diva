function toolLine(tool) {
  if (!tool) return "—";
  if (!tool.available) return `Missing · ${tool.detail || ""}`;
  return `${tool.version || "OK"} · ${tool.path || ""}`;
}

function capabilityList(capabilities) {
  if (!capabilities) return null;
  const entries = [
    ["Caption", capabilities.caption],
    ["Reference audio", capabilities.referenceAudio],
    ["Multiple references", capabilities.multipleReferenceAudio],
    ["Speaker embedding", capabilities.speakerEmbedding],
    ["Duration prediction", capabilities.durationPrediction],
    ["LoRA", capabilities.lora],
    ["Emoji", capabilities.emoji],
  ];
  return (
    <ul className="capability-list">
      {entries.map(([label, enabled]) => (
        <li key={label} className={enabled ? "ok" : "off"}>
          {enabled ? "✓" : "○"} {label}
        </li>
      ))}
    </ul>
  );
}

export function BackendDiagnostics({ diagnostics }) {
  if (!diagnostics) return null;
  const env = diagnostics.environment || {};
  const backend = diagnostics.backend || {};
  const python = diagnostics.python || {};
  const model = diagnostics.model || {};

  return (
    <section className="settings-section">
      <header className="settings-section-header">
        <h3>Diagnostics</h3>
        <p>環境、バックエンド、モデル、Capability をまとめて確認します。</p>
      </header>

      <dl className="diagnostics-dl">
        <div><dt>Git</dt><dd>{toolLine(env.git)}</dd></div>
        <div><dt>uv</dt><dd>{toolLine(env.uv)}</dd></div>
        <div><dt>Python</dt><dd>{toolLine(env.python)}</dd></div>
        <div><dt>Backend</dt><dd>{backend.state} · {backend.active_root}</dd></div>
        <div><dt>PyTorch</dt><dd>{python.pytorch || "—"}</dd></div>
        <div><dt>CUDA</dt><dd>{python.cuda_available ? "Available" : "Unavailable"}</dd></div>
        <div><dt>GPU</dt><dd>{python.gpu_name || "—"}</dd></div>
        <div><dt>Model</dt><dd>{model.checkpoint_label || "—"}</dd></div>
        <div><dt>Model loaded</dt><dd>{model.state}</dd></div>
      </dl>

      <div className="capability-block">
        <strong>Capabilities</strong>
        {capabilityList(diagnostics.capabilities)}
      </div>
    </section>
  );
}
