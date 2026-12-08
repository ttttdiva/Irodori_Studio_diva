import { useEffect, useMemo, useState } from "react";
import { SpinnerGap, Wrench } from "@phosphor-icons/react";
import { ClickHelp } from "./StudioUI.jsx";

const TORCH_LABELS = {
  cu128: "CUDA 12.8 (cu128)",
  cpu: "CPU",
  rocm: "ROCm",
  xpu: "XPU",
};

function statusLabel(status) {
  if (status?.ready) return "Ready";
  if (status?.installed) return "Installed";
  return "Not installed";
}

export function BackendManager({
  status,
  tools,
  busy,
  onInstall,
  onRepair,
  onUpdate,
  onModeChange,
  onValidateExternalPath,
  onApplyExternalPath,
  onTorchBackendChange,
}) {
  const mode = status?.mode || "external";
  const persistedPath = status?.external_path || "";
  const [draftPath, setDraftPath] = useState(persistedPath);
  const supportedBackends = status?.supported_torch_backends || ["cpu", "cu128", "rocm", "xpu"];
  const pathDirty = draftPath.trim() !== persistedPath.trim();

  useEffect(() => {
    setDraftPath(persistedPath);
  }, [persistedPath]);

  const torchOptions = useMemo(
    () => supportedBackends.map((value) => ({
      value,
      label: TORCH_LABELS[value] || value,
    })),
    [supportedBackends],
  );

  return (
    <section className="settings-section">
      <header className="settings-section-header">
        <div className="heading-with-help">
          <h3>Irodori-TTS Backend</h3>
          <ClickHelp label="Irodori-TTS Backend">Managed はアプリデータへ公式リポジトリを clone します。External は既存の手動配置を使います。</ClickHelp>
        </div>
      </header>

      <div className="backend-mode-row" role="radiogroup" aria-label="Backend mode">
        <label>
          <input
            type="radio"
            name="backend-mode"
            checked={mode === "managed"}
            onChange={() => onModeChange("managed")}
            disabled={busy}
          />
          Managed
        </label>
        <label>
          <input
            type="radio"
            name="backend-mode"
            checked={mode === "external"}
            onChange={() => onModeChange("external")}
            disabled={busy}
          />
          External
        </label>
      </div>

      <dl className="diagnostics-dl">
        <div><dt>Status</dt><dd>{statusLabel(status)}</dd></div>
        <div><dt>Repository</dt><dd>{status?.repository || "Aratako/Irodori-TTS"}</dd></div>
        <div><dt>Revision</dt><dd>{status?.current_revision?.slice(0, 12) || "Not installed"}</dd></div>
        <div><dt>Latest</dt><dd>{status?.latest_revision?.slice(0, 12) || "—"}</dd></div>
        <div><dt>Torch</dt><dd>{status?.torch_backend || "cu128"}</dd></div>
      </dl>

      {mode === "external" && (
        <label className="full-width">
          <span>External backend path</span>
          <input
            value={draftPath}
            placeholder="C:\AI\Irodori-TTS"
            onChange={(event) => setDraftPath(event.target.value)}
            disabled={busy}
          />
          <div className="modal-actions">
            <button
              className="secondary-button"
              type="button"
              onClick={() => onValidateExternalPath?.(draftPath)}
              disabled={busy || !draftPath.trim()}
            >
              Validate
            </button>
            <button
              className="primary-button"
              type="button"
              onClick={() => onApplyExternalPath?.(draftPath)}
              disabled={busy || !draftPath.trim() || !pathDirty}
            >
              Apply
            </button>
          </div>
        </label>
      )}

      {mode === "managed" && (
        <p className="settings-note"><small>{status?.managed_path}</small></p>
      )}

      <label>
        <span>Torch backend profile</span>
        <select
          value={status?.torch_backend || supportedBackends[0] || "cu128"}
          onChange={(event) => onTorchBackendChange(event.target.value)}
          disabled={busy}
        >
          {torchOptions.map((option) => (
            <option key={option.value} value={option.value}>{option.label}</option>
          ))}
        </select>
      </label>

      <div className="modal-actions">
        {mode === "managed" && !status?.ready && (
          <button className="primary-button" onClick={onInstall} disabled={busy || !tools?.git?.available || !tools?.uv?.available}>
            {busy ? <SpinnerGap className="spin" size={18} /> : <Wrench size={18} />}
            {busy ? "Installing…" : "Install Backend"}
          </button>
        )}
        {mode === "managed" && status?.ready && (
          <>
            <button className="secondary-button" onClick={onUpdate} disabled={busy}>Check for Updates</button>
            <button className="secondary-button" onClick={onRepair} disabled={busy}>Repair</button>
          </>
        )}
      </div>

      {!tools?.git?.available && <p className="settings-warning">Git が見つかりません。</p>}
      {!tools?.uv?.available && <p className="settings-warning">uv が見つかりません。Backend install failure ではなく、ツール未導入です。</p>}
    </section>
  );
}
