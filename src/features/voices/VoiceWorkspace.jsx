import { useEffect, useMemo, useState } from "react";
import {
  Check,
  CheckCircle,
  CloudArrowUp,
  FileAudio,
  FolderOpen,
  ImageSquare,
  GearSix,
  HardDrives,
  MagicWand,
  PencilSimple,
  Plus,
  Trash,
  UserSound,
  UsersThree,
  WarningCircle,
  Waveform,
  X,
} from "@phosphor-icons/react";

import { SortableList } from "../../components/SortableList.jsx";
import { ClickHelp } from "../../components/StudioUI.jsx";
import { VoiceThumbnail } from "../../components/VoiceThumbnail.jsx";
import {
  VOICE_SOURCE_LABELS,
  VOICE_SOURCE_TYPES,
  VOICE_PROFILE_LIMITS,
  normalizeVoiceApiNumber,
  normalizeVoiceReferencePaths,
  voiceDisplayName,
  voiceSourceTypeDescription,
  voiceStatus,
} from "../../voice-library.js";
import {
  DRAMA3_ENGINE,
  DRAMA3_DEFAULTS,
  DRAMA3_MODEL_IDS,
  isDrama3Voice,
  isDrama3VoicePath,
  normalizeDrama3Model,
  normalizeDrama3References,
  normalizeDrama3Seed,
  normalizeDrama3Tags,
  normalizeDrama3Temperature,
  normalizeDrama3TopK,
  normalizeDrama3TopP,
} from "../../drama3.js";
import {
  findVoiceNameCollision,
  findVoiceUsingAsset,
  trainedModelAssetPath,
  trainedModelMethod,
  trainedModelUsage,
} from "./voice-model-mapping.js";
import "./voice-workspace.css";

/*
 * VoiceWorkspace is intentionally presentational.  The parent owns project
 * persistence and API calls; this component only emits stable callback
 * payloads:
 *
 *   onSelectVoice(voiceId)
 *   onCreateVoice({ name, sourceType, refEmbed, refWavs, loraAdapter,
 *                   defaultCaption })
 *   onUpdateVoice(voiceId, patch)
 *   onRenameVoice(voiceId, name)       (optional; falls back to update)
 *   onDeleteVoice(voiceId)
 *   onReorderVoices(voices)
 *   onAddTrainedModel(model)           (Speaker Inversion)
 *   onApplyTrainedModel(model, voice)  (LoRA)
 *
 * `onChoosePath(kind, multiple, onSelected)` is the desktop path-picker hook.
 * The legacy `choosePath` prop is accepted as an alias so the existing App
 * dialog implementation can be wired without changing file semantics.
 */

const NOOP = () => {};

const CREATION_OPTIONS = [
  {
    type: "reference",
    icon: FileAudio,
    title: "参照音声から作る",
    description: "1件以上のWAVなどを登録して声質を参照します。",
  },
  {
    type: "speaker",
    icon: Waveform,
    title: "Speaker Inversionを使う",
    description: "学習済みの.safetensors埋め込みを指定します。",
  },
  {
    type: "drama3",
    icon: Waveform,
    title: "Drama3 voiceを使う",
    description: "既存voice.gguf、参照音声、または参照なしから選べます。",
  },
];

function modelKey(model) {
  return String(model?.id || trainedModelAssetPath(model) || model?.name || "model");
}

function fileName(path) {
  return String(path || "").split(/[\\/]/).filter(Boolean).pop() || "ファイル未選択";
}

function capabilityEnabled(capabilities, name) {
  // A capability object is optional while the backend is booting.  Keep the
  // editor usable until a runtime explicitly reports that a feature is not
  // supported; this also preserves saved values across model changes.
  return capabilities?.[name] == null ? true : Boolean(capabilities[name]);
}

function capabilityReason(name) {
  switch (name) {
    case "use_caption_condition":
      return "現在のモデルはVoice Design captionに非対応です。";
    case "use_speaker_condition":
      return "現在のモデルはSpeaker条件に非対応です。";
    case "supports_reference_audio":
      return "現在のモデルは参照音声に非対応です。";
    case "supports_multiple_reference_audio":
      return "現在のモデルは複数の参照音声に非対応です。";
    case "supports_lora":
      return "現在のモデルはLoRAに非対応です。";
    default:
      return "現在のモデルでは利用できません。";
  }
}

function dramaReferencesForVoice(voice) {
  const explicit = voice?.dramaReferences || voice?.drama_references;
  return normalizeDrama3References(
    Array.isArray(explicit) && explicit.length ? explicit : voice?.refWavs || explicit || [],
    voice?.referenceTranscripts || voice?.reference_transcripts || [],
  );
}

function dramaModeForVoice(voice) {
  if (["none", "voice", "reference"].includes(voice?.dramaMode)) return voice.dramaMode;
  if (voice?.dramaVoice && voice.dramaVoice !== "none") return "voice";
  if (dramaReferencesForVoice(voice).length) return "reference";
  return "none";
}

const DRAMA3_MODE_LABELS = Object.freeze({
  none: "参照なし",
  voice: "既存 voice.gguf",
  reference: "参照音声から作成",
});

function ReferenceFileList({ paths }) {
  const normalized = normalizeVoiceReferencePaths(paths);
  if (!normalized.length) {
    return <p className="voice-reference-empty">参照音声はまだ選択されていません。</p>;
  }
  return (
    <ul className="voice-reference-list" aria-label={`参照音声 ${normalized.length}件`}>
      {normalized.map((path, index) => (
        <li key={`${path}-${index}`}>
          <FileAudio size={16} aria-hidden="true" />
          <span>{fileName(path)}</span>
        </li>
      ))}
    </ul>
  );
}

function normalizeOptionalSeed(value) {
  if (value == null || (typeof value === "string" && !value.trim())) return null;
  const number = Number(value);
  return Number.isFinite(number) ? Math.round(number) : null;
}

function SourceBadge({ voice }) {
  const status = voiceStatus(voice);
  return (
    <span className={`voice-source-badge ${status.isUnset ? "unset" : ""}`}>
      {status.detail}
    </span>
  );
}

function EmptyState({ children }) {
  return <div className="voice-empty-state"><UsersThree size={28} /><span>{children}</span></div>;
}

function Drama3VoiceEditor({ voice, references, pathPicker, onUpdate }) {
  const mode = dramaModeForVoice(voice);
  const setMode = (nextMode) => {
    if (nextMode === "none") {
      onUpdate({ engine: DRAMA3_ENGINE, dramaMode: "none", dramaVoice: "none", dramaReferences: [], referenceTranscripts: [], refWavs: [] });
    } else if (nextMode === "voice") {
      onUpdate({ engine: DRAMA3_ENGINE, dramaMode: "voice", dramaVoice: voice.dramaVoice !== "none" ? voice.dramaVoice : "none", dramaReferences: [], referenceTranscripts: [], refWavs: [] });
    } else {
      onUpdate({ engine: DRAMA3_ENGINE, dramaMode: "reference", dramaVoice: "none" });
    }
  };
  const updateReferences = (next) => onUpdate({
    engine: DRAMA3_ENGINE,
    dramaMode: "reference",
    dramaVoice: "none",
    dramaReferences: next,
    referenceTranscripts: next.map((reference) => reference.transcript),
    refWavs: next.map((reference) => reference.path),
  });
  return (
    <fieldset className="voice-source-editor drama3-voice-editor">
      <legend>Drama3 voice <ClickHelp label="Drama3 voice">Drama3は参照なし、既存voice.gguf、参照音声と文字起こしの3モードです。Irodori専用のcaption・LoRA・CFG・ステップ設定は使いません。</ClickHelp></legend>
      <div className="voice-source-tabs drama3-mode-tabs">
        {["none", "voice", "reference"].map((item) => <button key={item} type="button" className={mode === item ? "active" : ""} onClick={() => setMode(item)}>{DRAMA3_MODE_LABELS[item]}</button>)}
      </div>
      {mode === "voice" && <label><span>voice.gguf <em>絶対パス · 必須</em></span><div className="voice-path-field"><input value={voice.dramaVoice === "none" ? "" : voice.dramaVoice || ""} onChange={(event) => onUpdate({ engine: DRAMA3_ENGINE, dramaVoice: event.target.value, dramaVoicePath: event.target.value })} placeholder="C:\\voices\\speaker.voice.gguf" /><button type="button" className="secondary-button" onClick={() => pathPicker?.("voice", false, (paths) => { const path = Array.isArray(paths) ? paths[0] : paths; onUpdate({ engine: DRAMA3_ENGINE, dramaVoice: path || "none", dramaVoicePath: path || "" }); })} disabled={!pathPicker}><FolderOpen size={17} />選択</button></div>{voice.dramaVoice && voice.dramaVoice !== "none" && !isDrama3VoicePath(voice.dramaVoice) && <p className="voice-capability-note">絶対パスの .voice.gguf を指定してください。</p>}</label>}
      {mode === "reference" && <>
        <label><span>参照音声 <em>各ファイルの文字起こし必須</em></span><ReferenceFileList paths={references.map((reference) => reference.path)} /><div className="voice-reference-actions"><button type="button" className="secondary-button" onClick={() => pathPicker?.("reference", true, (paths) => { const added = (Array.isArray(paths) ? paths : [paths]).filter(Boolean).map((path) => ({ path, transcript: "" })); updateReferences([...references, ...added]); })} disabled={!pathPicker}><FolderOpen size={17} />音声を追加</button></div></label>
        <div className="drama3-reference-editor">{references.map((reference, index) => <label key={`${reference.path}-${index}`}><span>{fileName(reference.path)}の文字起こし</span><textarea rows="2" value={reference.transcript} onChange={(event) => updateReferences(references.map((item, itemIndex) => itemIndex === index ? { ...item, transcript: event.target.value } : item))} placeholder="この音声で話している内容" /></label>)}</div>
      </>}
      <label><span>本文へ付けるタグ</span><textarea rows="2" value={voice.dramaTags || ""} onChange={(event) => onUpdate({ dramaTags: normalizeDrama3Tags(event.target.value) })} placeholder="例：[優しく] [ナレーション]" /></label>
      <div className="drama3-sampling-grid">
        <label><span>モデル</span><select value={normalizeDrama3Model(voice.dramaModel)} onChange={(event) => onUpdate({ dramaModel: event.target.value })}>{DRAMA3_MODEL_IDS.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select></label>
        <label><span>Temperature</span><input type="number" min="0.000001" max="2" step="any" value={normalizeDrama3Temperature(voice.dramaTemperature)} onChange={(event) => onUpdate({ dramaTemperature: normalizeDrama3Temperature(event.target.value) })} /></label>
        <label><span>Top K</span><input type="number" min="1" max="1000" step="1" value={normalizeDrama3TopK(voice.dramaTopK)} onChange={(event) => onUpdate({ dramaTopK: normalizeDrama3TopK(event.target.value) })} /></label>
        <label><span>Top P</span><input type="number" min="0" max="1" step="any" value={normalizeDrama3TopP(voice.dramaTopP)} onChange={(event) => onUpdate({ dramaTopP: normalizeDrama3TopP(event.target.value) })} /></label>
        <label><span>Seed</span><input type="number" min="0" value={voice.dramaSeed ?? ""} onChange={(event) => onUpdate({ dramaSeed: normalizeDrama3Seed(event.target.value) })} placeholder="ランダム" /></label>
      </div>
      <button type="button" className="secondary-button drama3-engine-switch" onClick={() => onUpdate({ engine: "irodori" })}>Irodori設定へ戻す</button>
    </fieldset>
  );
}

export function VoiceWorkspace({
  voices = [],
  selectedVoiceId = null,
  startCreating = false,
  trainedModels = [],
  voiceSaveState = null,
  serverVoiceProfiles = [],
  onSelectVoice = NOOP,
  onCreateVoice = NOOP,
  onUpdateVoice = NOOP,
  onChangeThumbnail = NOOP,
  onRenameVoice,
  onDeleteVoice = NOOP,
  onReorderVoices = NOOP,
  onSave = NOOP,
  onAddTrainedModel = NOOP,
  onApplyTrainedModel = NOOP,
  onChoosePath,
  choosePath: choosePathProp,
  // `runtimeCapabilities` is normally the loaded model status object.  The
  // aliases keep this presentational component compatible with callers that
  // already use `capabilities`/`modelCapabilities` while the model is loading.
  runtimeCapabilities,
  capabilities,
  modelCapabilities,
  model,
  // Direct flag props are accepted for lightweight embedders/tests that do
  // not construct a model-status object.
  use_caption_condition,
  use_speaker_condition,
  supports_reference_audio,
  supports_multiple_reference_audio,
  supports_lora,
  notify = NOOP,
}) {
  const selectedVoice = useMemo(
    () => voices.find((voice) => voice.id === selectedVoiceId) || voices[0] || null,
    [selectedVoiceId, voices],
  );
  const capabilityFlags = {
    ...(model || {}),
    ...(modelCapabilities || {}),
    ...(capabilities || {}),
    ...(runtimeCapabilities || {}),
    ...(use_caption_condition == null ? {} : { use_caption_condition }),
    ...(use_speaker_condition == null ? {} : { use_speaker_condition }),
    ...(supports_reference_audio == null ? {} : { supports_reference_audio }),
    ...(supports_multiple_reference_audio == null ? {} : { supports_multiple_reference_audio }),
    ...(supports_lora == null ? {} : { supports_lora }),
  };
  const selectedIsDrama3 = isDrama3Voice(selectedVoice);
  const selectedDramaReferences = dramaReferencesForVoice(selectedVoice);
  const supportsCaption = !selectedIsDrama3 && capabilityEnabled(capabilityFlags, "use_caption_condition");
  const supportsSpeaker = !selectedIsDrama3 && capabilityEnabled(capabilityFlags, "use_speaker_condition");
  const supportsReference = !selectedIsDrama3 && capabilityEnabled(capabilityFlags, "supports_reference_audio");
  const supportsMultipleReference = !selectedIsDrama3 && capabilityEnabled(capabilityFlags, "supports_multiple_reference_audio");
  const supportsLora = !selectedIsDrama3 && capabilityEnabled(capabilityFlags, "supports_lora");
  const pathPicker = onChoosePath || choosePathProp;
  const [createType, setCreateType] = useState(startCreating ? "none" : null);
  const [createName, setCreateName] = useState("");
  const [createPaths, setCreatePaths] = useState([]);
  const [createDramaMode, setCreateDramaMode] = useState("voice");
  const [createDramaTranscript, setCreateDramaTranscript] = useState("");
  const [createDramaTags, setCreateDramaTags] = useState("");
  const [createDramaModel, setCreateDramaModel] = useState(DRAMA3_DEFAULTS.model);
  const [createDramaTemperature, setCreateDramaTemperature] = useState(DRAMA3_DEFAULTS.temperature);
  const [createDramaTopK, setCreateDramaTopK] = useState(DRAMA3_DEFAULTS.topK);
  const [createDramaTopP, setCreateDramaTopP] = useState(DRAMA3_DEFAULTS.topP);
  const [createDramaSeed, setCreateDramaSeed] = useState(DRAMA3_DEFAULTS.seed);
  const [createError, setCreateError] = useState("");
  const [createBusy, setCreateBusy] = useState(false);
  const [renameOpen, setRenameOpen] = useState(false);
  const [renameValue, setRenameValue] = useState("");
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [thumbnailBusy, setThumbnailBusy] = useState(false);
  const [targetByModel, setTargetByModel] = useState({});
  const [trainedBusy, setTrainedBusy] = useState(null);

  useEffect(() => {
    if (selectedVoice) setRenameValue(selectedVoice.name || "");
  }, [selectedVoice]);

  const openCreation = (type) => {
    setCreateType(type);
    setCreateName("");
    setCreatePaths([]);
    setCreateDramaMode(type === "drama3" ? "voice" : "none");
    setCreateDramaTranscript("");
    setCreateDramaTags("");
    setCreateDramaModel(DRAMA3_DEFAULTS.model);
    setCreateDramaTemperature(DRAMA3_DEFAULTS.temperature);
    setCreateDramaTopK(DRAMA3_DEFAULTS.topK);
    setCreateDramaTopP(DRAMA3_DEFAULTS.topP);
    setCreateDramaSeed(DRAMA3_DEFAULTS.seed);
    setCreateError("");
  };

  const closeCreation = () => {
    if (createBusy) return;
    setCreateType(null);
    setCreateError("");
  };

  const selectPath = (kind, multiple, setter) => {
    if (!pathPicker) return;
    pathPicker(kind, multiple, (paths) => {
      const next = Array.isArray(paths) ? paths : [paths];
      const normalized = normalizeVoiceReferencePaths(next);
      setter(kind === "reference" ? normalized : normalized.slice(0, 1));
    });
  };

  const chooseReferenceFiles = (mode, currentPaths, setter) => {
    if (!pathPicker || !supportsReference) return;
    // Replacing may still be useful for a single-reference model.  Adding is
    // intentionally disabled when the runtime cannot consume multiple files.
    if (mode === "add" && !supportsMultipleReference) return;
    const allowMultiple = mode === "add" || supportsMultipleReference;
    pathPicker("reference", allowMultiple, (paths) => {
      const next = Array.isArray(paths) ? paths : [paths];
      const normalized = normalizeVoiceReferencePaths(next);
      const current = normalizeVoiceReferencePaths(currentPaths);
      setter(mode === "add" ? normalizeVoiceReferencePaths([...current, ...normalized]) : normalized);
    });
  };

  const submitCreation = async (event) => {
    event.preventDefault();
    const name = createName.trim();
    const paths = normalizeVoiceReferencePaths(createPaths);
    if (!name) {
      setCreateError("ボイス名を入力してください");
      return;
    }
    if (findVoiceNameCollision(voices, name)) {
      setCreateError("同じ名前のボイスがすでにあります。別の名前を入力してください");
      return;
    }
    if (createType === "reference" && !supportsReference) {
      setCreateError(capabilityReason("supports_reference_audio"));
      return;
    }
    if (createType === "speaker" && !supportsSpeaker) {
      setCreateError(capabilityReason("use_speaker_condition"));
      return;
    }
    if (createType === "speaker" && !paths[0]) {
      setCreateError("Speaker Inversionの.safetensorsファイルを選択してください");
      return;
    }
    if (createType === "reference" && !paths.length) {
      setCreateError("参照音声ファイルを1件以上選択してください");
      return;
    }
    if (createType === "drama3" && createDramaMode === "voice" && !isDrama3VoicePath(paths[0])) {
      setCreateError("Drama3 voice fileは絶対パスの .voice.gguf を選択してください");
      return;
    }
    if (createType === "drama3" && createDramaMode === "reference" && (!paths.length || !createDramaTranscript.trim())) {
      setCreateError("参照音声と文字起こしを入力してください");
      return;
    }
    const duplicate = createType === "speaker"
      ? findVoiceUsingAsset(voices, paths[0], "speaker_inversion")
      : createType === "reference"
        ? paths.map((path) => findVoiceUsingAsset(voices, path)).find(Boolean)
        : null;
    if (duplicate) {
      setCreateError(`この素材は「${voiceDisplayName(duplicate)}」で使用中です`);
      return;
    }
    const dramaReferences = createType === "drama3" && createDramaMode === "reference"
      ? paths.map((path) => ({ path, transcript: createDramaTranscript.trim() }))
      : [];
    const payload = {
      name,
      sourceType: createType === "drama3" ? "none" : createType,
      engine: createType === "drama3" ? DRAMA3_ENGINE : "irodori",
      dramaMode: createType === "drama3" ? createDramaMode : "none",
      refEmbed: createType === "speaker" ? paths[0] : "",
      refWavs: createType === "reference" ? paths : [],
      dramaModel: createType === "drama3" ? normalizeDrama3Model(createDramaModel) : DRAMA3_DEFAULTS.model,
      dramaVoice: createType === "drama3" && createDramaMode === "voice" ? paths[0] : "none",
      dramaReferences,
      referenceTranscripts: dramaReferences.map((reference) => reference.transcript),
      dramaTags: createType === "drama3" ? normalizeDrama3Tags(createDramaTags) : "",
      dramaTemperature: createType === "drama3" ? normalizeDrama3Temperature(createDramaTemperature) : DRAMA3_DEFAULTS.temperature,
      dramaTopK: createType === "drama3" ? normalizeDrama3TopK(createDramaTopK) : DRAMA3_DEFAULTS.topK,
      dramaTopP: createType === "drama3" ? normalizeDrama3TopP(createDramaTopP) : DRAMA3_DEFAULTS.topP,
      dramaSeed: createType === "drama3" ? normalizeDrama3Seed(createDramaSeed) : null,
      loraAdapter: "",
      defaultCaption: "",
    };
    setCreateBusy(true);
    try {
      await onCreateVoice(payload);
      notify(`「${name}」をボイスライブラリへ追加しました`, "success");
      // Do not call closeCreation here: React state updates are asynchronous
      // and createBusy is still true until the finally block runs.
      setCreateType(null);
      setCreateError("");
    } catch (error) {
      setCreateError(error?.message || "ボイスを追加できませんでした");
    } finally {
      setCreateBusy(false);
    }
  };

  const updateSelected = (patch) => {
    if (selectedVoice) onUpdateVoice(selectedVoice.id, patch);
  };

  const setThumbnail = (path) => {
    if (!selectedVoice?.apiProfileId) {
      notify("先にボイスを保存してください", "error");
      return;
    }
    const id = selectedVoice.id;
    setThumbnailBusy(true);
    Promise.resolve(onChangeThumbnail(id, path))
      .catch((error) => notify(error?.message || "サムネイルを設定できませんでした", "error"))
      .finally(() => setThumbnailBusy(false));
  };

  const chooseThumbnail = () => {
    if (!pathPicker || thumbnailBusy) return;
    pathPicker("image", false, (paths) => {
      const path = Array.isArray(paths) ? paths[0] : paths;
      if (path) setThumbnail(path);
    });
  };

  const updateApiNumber = (voiceField, apiField, value) => {
    updateSelected({ [voiceField]: normalizeVoiceApiNumber(apiField, value) });
  };

  const submitRename = (event) => {
    event.preventDefault();
    if (!selectedVoice) return;
    const nextName = renameValue.trim();
    if (!nextName) return;
    if (findVoiceNameCollision(voices, nextName, { excludeId: selectedVoice.id })) return;
    if (onRenameVoice) onRenameVoice(selectedVoice.id, nextName);
    else onUpdateVoice(selectedVoice.id, { name: nextName });
    setRenameOpen(false);
  };

  const scrollToTrainedModels = () => {
    document.getElementById("voice-trained-models")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const useSpeakerModel = async (model) => {
    if (!supportsSpeaker) {
      notify(capabilityReason("use_speaker_condition"), "error");
      return;
    }
    setTrainedBusy(modelKey(model));
    try {
      await onAddTrainedModel(model);
      notify(`「${model.name || "学習済みモデル"}」をボイスライブラリへ追加しました`, "success");
    } catch (error) {
      notify(error?.message || "学習済みボイスを追加できませんでした", "error");
    } finally {
      setTrainedBusy(null);
    }
  };

  const useLoraModel = async (model) => {
    if (!supportsLora) {
      notify(capabilityReason("supports_lora"), "error");
      return;
    }
    const targetId = targetByModel[modelKey(model)] || selectedVoice?.id;
    const target = voices.find((voice) => voice.id === targetId);
    if (!target) return;
    setTrainedBusy(modelKey(model));
    try {
      await onApplyTrainedModel(model, target);
      notify(`LoRAを「${voiceDisplayName(target)}」へ適用しました`, "success");
    } catch (error) {
      notify(error?.message || "LoRAを適用できませんでした", "error");
    } finally {
      setTrainedBusy(null);
    }
  };

  const renderVoiceCard = (voice, index, sortable = {}) => {
    const active = selectedVoice?.id === voice.id;
    const status = voiceStatus(voice);
    return (
      <article
        {...(sortable.containerProps || {})}
        className={`voice-library-card ${active ? "selected" : ""} ${sortable.isDragging ? "dragging" : ""}`}
        onClick={() => onSelectVoice(voice.id)}
      >
        <VoiceThumbnail voice={voice} size={44} />
        <div className="voice-library-card-copy">
          <strong>{voiceDisplayName(voice)}</strong>
          <span><SourceBadge voice={voice} />{status.isUnset ? "声質未設定" : status.configured ? "設定済み" : "素材未選択"}</span>
        </div>
        <button
          type="button"
          className="voice-drag-handle"
          aria-label={`${voiceDisplayName(voice)}を並べ替え`}
          {...(sortable.handleProps || {})}
          onClick={(event) => event.stopPropagation()}
        >
          <Waveform size={17} />
        </button>
        {active && <CheckCircle className="voice-selected-mark" size={19} weight="fill" />}
      </article>
    );
  };

  return (
    <main className="voice-workspace">
      <header className="voice-workspace-header">
        <div>
          <span className="eyebrow">VOICE LIBRARY</span>
          <div className="heading-with-help"><h1>ボイス</h1><ClickHelp label="ボイス">ベースモデルへ与える話者・声質の設定です。</ClickHelp></div>
        </div>
        <div className="voice-save-status" data-status={voiceSaveState?.status || ""}>
          {voiceSaveState?.status === "saving" || voiceSaveState?.status === "pending" ? <CloudArrowUp size={18} /> : <Check size={18} />}
          <span>{voiceSaveState?.message || "変更は自動保存されます"}</span>
          <button type="button" className="secondary-button" onClick={onSave}>今すぐ保存</button>
        </div>
      </header>

      <div className="voice-workspace-scroll">
        <section className="voice-concept-card">
          <div className="voice-concept-copy">
            <span className="voice-step">1</span>
            <div><strong>声質の作り方を選ぶ</strong><ClickHelp label="声質の作り方">参照音声、Speaker Inversion、学習済みモデルから選択できます。</ClickHelp></div>
          </div>
          <div className="voice-creation-ctas">
            {CREATION_OPTIONS.map(({ type, icon: Icon, title, description }) => (
              <div className="voice-creation-cta-wrap" key={type}>
                <button
                  type="button"
                  className="voice-creation-cta"
                  onClick={() => openCreation(type)}
                  disabled={(type === "reference" && !supportsReference) || (type === "speaker" && !supportsSpeaker)}
                  title={!supportsReference && type === "reference" ? capabilityReason("supports_reference_audio") : !supportsSpeaker && type === "speaker" ? capabilityReason("use_speaker_condition") : undefined}
                >
                  <span className="voice-creation-icon"><Icon size={23} /></span>
                  <span><strong>{title}</strong></span>
                  <Plus size={18} />
                </button>
                <ClickHelp label={title}>{description}</ClickHelp>
              </div>
            ))}
            <div className="voice-creation-cta-wrap">
              <button type="button" className="voice-creation-cta trained" onClick={scrollToTrainedModels}>
                <span className="voice-creation-icon"><MagicWand size={23} /></span>
                <span><strong>学習済みボイスを使う</strong></span>
                <Plus size={18} />
              </button>
              <ClickHelp label="学習済みボイスを使う">完了したモデルをワンクリックで登録します。</ClickHelp>
            </div>
          </div>
          <button type="button" className="voice-unset-link" onClick={() => openCreation("none")}>
            <WarningCircle size={17} />参照なしで明示的に作成（詳細）
          </button>
        </section>

        {createType && <section className="voice-create-panel">
          <header><div><span className="eyebrow">NEW VOICE</span><h2>{createType === "drama3" ? "Drama3 voiceから追加" : `${VOICE_SOURCE_LABELS[createType]}から追加`}</h2></div><button type="button" className="voice-close-button" onClick={closeCreation} aria-label="追加フォームを閉じる"><X size={20} /></button></header>
          <form onSubmit={submitCreation}>
            <label><span>ボイス名 <em>必須</em></span><input autoFocus maxLength={VOICE_PROFILE_LIMITS.name} value={createName} onChange={(event) => setCreateName(event.target.value)} placeholder="例：Usako" /></label>
            {createType === "speaker" && <label><span>Speaker Inversion (.safetensors) <em>必須</em></span><div className="voice-path-field"><input value={createPaths[0] || ""} onChange={(event) => setCreatePaths(event.target.value ? [event.target.value] : [])} placeholder="埋め込みファイルのパス" disabled={!supportsSpeaker} /><button type="button" className="secondary-button" onClick={() => selectPath("speaker", false, (paths) => setCreatePaths(paths))} disabled={!pathPicker || !supportsSpeaker}><FolderOpen size={17} />選択</button></div>{!supportsSpeaker && <p className="voice-capability-note">{capabilityReason("use_speaker_condition")}</p>}</label>}
            {createType === "reference" && <label><span>参照音声ファイル <em>1件以上</em></span><ReferenceFileList paths={createPaths} /><div className="voice-reference-actions"><button type="button" className="secondary-button" onClick={() => chooseReferenceFiles("add", createPaths, setCreatePaths)} disabled={!pathPicker || !supportsReference || !supportsMultipleReference}><FolderOpen size={17} />音声ファイルを追加</button><button type="button" className="secondary-button" onClick={() => chooseReferenceFiles("replace", createPaths, setCreatePaths)} disabled={!pathPicker || !supportsReference}><FolderOpen size={17} />置換</button></div>{!supportsReference && <p className="voice-capability-note">{capabilityReason("supports_reference_audio")}</p>}{supportsReference && !supportsMultipleReference && <p className="voice-capability-note">{capabilityReason("supports_multiple_reference_audio")}</p>}</label>}
            {createType === "none" && <p className="voice-unset-note"><WarningCircle size={18} />話者条件を指定せず生成します。発話ごとの声質は安定しにくくなります。</p>}
            {createType === "drama3" && <section className="drama3-create-fields">
              <label><span>Drama3の使い方</span><select value={createDramaMode} onChange={(event) => { setCreateDramaMode(event.target.value); setCreatePaths([]); setCreateDramaTranscript(""); }}><option value="none">{DRAMA3_MODE_LABELS.none}</option><option value="voice">{DRAMA3_MODE_LABELS.voice}</option><option value="reference">{DRAMA3_MODE_LABELS.reference}</option></select></label>
              {createDramaMode === "voice" && <label><span>voice.gguf <em>絶対パス</em></span><div className="voice-path-field"><input value={createPaths[0] || ""} onChange={(event) => setCreatePaths(event.target.value ? [event.target.value] : [])} placeholder="C:\\voices\\speaker.voice.gguf" /><button type="button" className="secondary-button" onClick={() => pathPicker?.("voice", false, (paths) => setCreatePaths(Array.isArray(paths) ? paths.slice(0, 1) : [paths]))} disabled={!pathPicker}><FolderOpen size={17} />選択</button></div></label>}
              {createDramaMode === "reference" && <><label><span>参照音声 <em>文字起こし必須</em></span><ReferenceFileList paths={createPaths} /><div className="voice-reference-actions"><button type="button" className="secondary-button" onClick={() => pathPicker?.("reference", true, (paths) => setCreatePaths(Array.isArray(paths) ? paths : [paths]))} disabled={!pathPicker}><FolderOpen size={17} />音声を追加</button></div></label><label><span>参照音声の文字起こし</span><textarea rows="3" value={createDramaTranscript} onChange={(event) => setCreateDramaTranscript(event.target.value)} placeholder="選択した各音声に共通する文字起こし" /></label></>}
              <label><span>本文へ付けるタグ</span><textarea rows="2" value={createDramaTags} onChange={(event) => setCreateDramaTags(event.target.value)} placeholder="例：[優しく] [ナレーション]" /></label>
              <div className="drama3-sampling-grid"><label><span>モデル</span><select value={createDramaModel} onChange={(event) => setCreateDramaModel(event.target.value)}>{DRAMA3_MODEL_IDS.map((modelId) => <option key={modelId} value={modelId}>{modelId}</option>)}</select></label><label><span>Temperature</span><input type="number" min="0.000001" max="2" step="any" value={createDramaTemperature} onChange={(event) => setCreateDramaTemperature(Number(event.target.value))} /></label><label><span>Top K</span><input type="number" min="1" max="1000" step="1" value={createDramaTopK} onChange={(event) => setCreateDramaTopK(Number(event.target.value))} /></label><label><span>Top P</span><input type="number" min="0" max="1" step="any" value={createDramaTopP} onChange={(event) => setCreateDramaTopP(Number(event.target.value))} /></label><label><span>Seed</span><input type="number" min="0" value={createDramaSeed ?? ""} onChange={(event) => setCreateDramaSeed(normalizeDrama3Seed(event.target.value))} placeholder="ランダム" /></label></div>
            </section>}
            {createError && <p className="voice-form-error" role="alert"><WarningCircle size={17} />{createError}</p>}
            <div className="voice-form-actions"><button type="button" className="secondary-button" onClick={closeCreation} disabled={createBusy}>キャンセル</button><button type="submit" className="primary-button" disabled={createBusy}>{createBusy ? "追加中…" : "ボイスを追加"}</button></div>
          </form>
        </section>}

        <section className="voice-library-layout">
          <aside className="voice-list-panel">
            <header><div><span className="eyebrow">PROFILES</span><h2>登録済みボイス</h2></div><span className="voice-count">{voices.length}</span></header>
            {voices.length ? <SortableList
              items={voices}
              label="ボイス"
              onReorder={onReorderVoices}
              renderItem={(voice, index, sortable) => renderVoiceCard(voice, index, sortable)}
              renderOverlay={(voice, index) => renderVoiceCard(voice, index, { isDragging: true })}
            /> : <EmptyState>まだボイスがありません。上の作り方から追加してください。</EmptyState>}
          </aside>

          <section className="voice-editor-panel">
            {selectedVoice ? <>
              <header className="voice-editor-header"><div className="voice-editor-identity"><VoiceThumbnail voice={selectedVoice} size={66} /><div><span className="eyebrow">VOICE PROFILE</span><h2>{voiceDisplayName(selectedVoice)}</h2><SourceBadge voice={selectedVoice} /></div></div><div className="voice-editor-actions"><button type="button" className="secondary-button" onClick={() => { setRenameValue(selectedVoice.name || ""); setRenameOpen((current) => !current); }}><PencilSimple size={16} />名前を変更</button><button type="button" className="danger-button" onClick={() => setDeleteOpen(true)} disabled={voices.length <= 1}><Trash size={16} />削除</button></div></header>
              {renameOpen && <form className="voice-rename-form" onSubmit={submitRename}><input maxLength={VOICE_PROFILE_LIMITS.name} value={renameValue} onChange={(event) => setRenameValue(event.target.value)} aria-label="ボイス名" /><button type="submit" className="primary-button">保存</button><button type="button" className="secondary-button" onClick={() => setRenameOpen(false)}>キャンセル</button></form>}
              {deleteOpen && <div className="voice-delete-confirm"><WarningCircle size={19} /><span>「{voiceDisplayName(selectedVoice)}」を削除しますか？生成行の参照は別のボイスへ移してください。</span><button type="button" className="danger-button" onClick={() => { onDeleteVoice(selectedVoice.id); setDeleteOpen(false); }}>削除する</button><button type="button" className="secondary-button" onClick={() => setDeleteOpen(false)}>キャンセル</button></div>}

              <section className="voice-thumbnail-editor" aria-label="ボイスのサムネイル">
                <div className="voice-thumbnail-editor-title">
                  <ImageSquare size={18} aria-hidden="true" />
                  <strong>サムネイル画像</strong>
                  <span>PNG / JPEG / WebP · 最大8MB</span>
                </div>
                <div className="voice-thumbnail-editor-actions">
                  <button type="button" className="secondary-button" onClick={chooseThumbnail} disabled={!pathPicker || thumbnailBusy || !selectedVoice.apiProfileId}>
                    <FolderOpen size={17} />{thumbnailBusy ? "設定中…" : selectedVoice.thumbnailPath ? "画像を変更" : "画像を選択"}
                  </button>
                  {selectedVoice.thumbnailPath && <button type="button" className="secondary-button" onClick={() => setThumbnail(null)} disabled={thumbnailBusy}><Trash size={16} />削除</button>}
                  {!selectedVoice.apiProfileId && <small>ボイスを保存すると画像を設定できます。</small>}
                </div>
              </section>

              {!selectedIsDrama3 && <fieldset className="voice-source-editor"><legend>声質ソース <ClickHelp label="声質ソース">{voiceSourceTypeDescription(selectedVoice.sourceType)}</ClickHelp></legend><div className="voice-source-tabs">{VOICE_SOURCE_TYPES.map((type) => {
                const unsupported = type === "reference" ? !supportsReference : type === "speaker" ? !supportsSpeaker : false;
                const reason = type === "reference" ? "supports_reference_audio" : "use_speaker_condition";
                return <button key={type} type="button" className={selectedVoice.sourceType === type ? "active" : ""} onClick={() => updateSelected({ sourceType: type })} disabled={unsupported} title={unsupported ? capabilityReason(reason) : undefined}>{VOICE_SOURCE_LABELS[type]}</button>;
              })}</div><button type="button" className="secondary-button drama3-engine-switch" onClick={() => { const references = (selectedVoice.refWavs || []).map((path, index) => ({ path, transcript: selectedVoice.referenceTranscripts?.[index] || "" })); const mode = selectedVoice.dramaVoice && selectedVoice.dramaVoice !== "none" ? "voice" : references.length ? "reference" : "none"; updateSelected({ engine: DRAMA3_ENGINE, dramaMode: mode, dramaVoice: selectedVoice.dramaVoice || "none", dramaReferences: references, referenceTranscripts: references.map((reference) => reference.transcript) }); }}>Drama3設定を開く</button>{(!supportsReference || !supportsSpeaker) && <p className="voice-capability-note">{[!supportsReference && capabilityReason("supports_reference_audio"), !supportsSpeaker && capabilityReason("use_speaker_condition")].filter(Boolean).join(" ")}</p>}
                {selectedVoice.sourceType === "speaker" && <label><span>Speaker Inversionファイル</span><div className="voice-path-field"><input value={selectedVoice.refEmbed || ""} onChange={(event) => updateSelected({ refEmbed: event.target.value })} placeholder=".safetensorsのパス" disabled={!supportsSpeaker} /><button type="button" className="secondary-button" onClick={() => selectPath("speaker", false, (paths) => updateSelected({ refEmbed: paths[0] || "" }))} disabled={!pathPicker || !supportsSpeaker}><FolderOpen size={17} />選択</button></div>{!supportsSpeaker && <p className="voice-capability-note">{capabilityReason("use_speaker_condition")}</p>}</label>}
                {selectedVoice.sourceType === "reference" && <label><span>参照音声ファイル</span><ReferenceFileList paths={selectedVoice.refWavs} /><div className="voice-reference-actions"><button type="button" className="secondary-button" onClick={() => chooseReferenceFiles("add", selectedVoice.refWavs, (paths) => updateSelected({ refWavs: paths }))} disabled={!pathPicker || !supportsReference || !supportsMultipleReference}><FolderOpen size={17} />音声ファイルを追加</button><button type="button" className="secondary-button" onClick={() => chooseReferenceFiles("replace", selectedVoice.refWavs, (paths) => updateSelected({ refWavs: paths }))} disabled={!pathPicker || !supportsReference}><FolderOpen size={17} />置換</button></div>{!supportsReference && <p className="voice-capability-note">{capabilityReason("supports_reference_audio")}</p>}{supportsReference && !supportsMultipleReference && <p className="voice-capability-note">{capabilityReason("supports_multiple_reference_audio")}</p>}</label>}
                {selectedVoice.sourceType === "none" && <div className="voice-unset-note"><WarningCircle size={18} /><span><strong>参照なし</strong><br />声質未設定。必要に応じて参照音声またはSpeaker Inversionを選択してください。</span></div>}
              </fieldset>}

              {selectedIsDrama3 && <Drama3VoiceEditor voice={selectedVoice} references={selectedDramaReferences} pathPicker={pathPicker} onUpdate={(patch) => updateSelected(patch)} />}

              <section className="voice-editor-section voice-caption-section"><header><div><span className="eyebrow">VOICE DESIGN</span><div className="heading-with-help"><h3>既定のキャプション</h3><ClickHelp label="既定のキャプション">生成時に毎回使う声質の説明です。行ごとのキャプションが優先されます。</ClickHelp></div></div></header><textarea className="voice-caption-textarea" rows="4" maxLength={VOICE_PROFILE_LIMITS.defaultCaption} value={selectedVoice.defaultCaption || ""} onChange={(event) => updateSelected({ defaultCaption: event.target.value })} placeholder="例：落ち着いた、明るく自然な声" disabled={!supportsCaption} />{!supportsCaption && <p className="voice-capability-note">{capabilityReason("use_caption_condition")}</p>}</section>

              <div className="voice-details-with-help"><details className="voice-advanced-details"><summary><GearSix size={18} /><span><strong>Advanced</strong></span></summary><section className="voice-editor-section"><div className="voice-path-field"><input value={selectedVoice.loraAdapter || ""} onChange={(event) => updateSelected({ loraAdapter: event.target.value })} placeholder="checkpoint_final ディレクトリのパス" disabled={!supportsLora} /><button type="button" className="secondary-button" onClick={() => selectPath("lora", false, (paths) => updateSelected({ loraAdapter: paths[0] || "" }))} disabled={!pathPicker || !supportsLora}><FolderOpen size={17} />選択</button></div>{!supportsLora && <p className="voice-capability-note">{capabilityReason("supports_lora")}</p>}</section></details><ClickHelp label="LoRA adapter">このボイスへ追加するLoRAのディレクトリです。</ClickHelp></div>

              <div className="voice-details-with-help"><details className="voice-api-details">
                <summary><GearSix size={18} /><span><strong>外部API（VOICEVOX互換）</strong></span></summary>
                {selectedIsDrama3 && <p className="voice-capability-note">Drama3ではVOICEVOX互換のIrodoriパラメータを使用しません。保存済みの値は保持されます。</p>}
                <fieldset className="voice-api-fields" disabled={selectedIsDrama3}>
                  <label className="voice-checkbox"><input type="checkbox" checked={Boolean(selectedVoice.apiEnabled)} onChange={(event) => updateSelected({ apiEnabled: event.target.checked })} /><span>VOICEVOX互換APIへ公開する</span></label>
                  {selectedVoice.apiEnabled && <>
                    <div className="voice-api-identifiers" aria-label="サーバー発行の識別子">
                      <span><span>プロフィールID</span><output aria-readonly="true">{selectedVoice.apiProfileId ?? "未保存"}</output></span>
                      <span><span>スタイルID</span><output aria-readonly="true">{selectedVoice.apiStyleId ?? "未発行"}</output></span>
                    </div>
                    <div className="voice-api-readonly-field"><span>話者UUID</span><output aria-readonly="true">{selectedVoice.apiSpeakerUuid || "未発行"}</output></div>
                    <label><span>スタイル名</span><input maxLength={VOICE_PROFILE_LIMITS.styleName} value={selectedVoice.apiStyleName || "ノーマル"} onChange={(event) => updateSelected({ apiStyleName: event.target.value })} /></label>
                    <div className="voice-api-grid">
                      <label><span>話速</span><input type="number" min={VOICE_PROFILE_LIMITS.speed.min} max={VOICE_PROFILE_LIMITS.speed.max} step="0.01" value={normalizeVoiceApiNumber("speed", selectedVoice.apiSpeed)} onChange={(event) => updateApiNumber("apiSpeed", "speed", event.target.value)} /></label>
                      <label><span>推論ステップ</span><input type="number" min={VOICE_PROFILE_LIMITS.numSteps.min} max={VOICE_PROFILE_LIMITS.numSteps.max} step="1" value={normalizeVoiceApiNumber("numSteps", selectedVoice.apiNumSteps)} onChange={(event) => updateApiNumber("apiNumSteps", "numSteps", event.target.value)} /></label>
                      <label><span>シード</span><input type="number" step="1" value={selectedVoice.apiSeed ?? ""} onChange={(event) => updateSelected({ apiSeed: normalizeOptionalSeed(event.target.value) })} /></label>
                    </div>
                    <div className="voice-api-grid">
                      <label><span>文章CFG</span><input type="number" min={VOICE_PROFILE_LIMITS.cfgScaleText.min} max={VOICE_PROFILE_LIMITS.cfgScaleText.max} step="0.1" value={normalizeVoiceApiNumber("cfgScaleText", selectedVoice.apiCfgScaleText)} onChange={(event) => updateApiNumber("apiCfgScaleText", "cfgScaleText", event.target.value)} /></label>
                      <label><span>キャプションCFG</span><input type="number" min={VOICE_PROFILE_LIMITS.cfgScaleCaption.min} max={VOICE_PROFILE_LIMITS.cfgScaleCaption.max} step="0.1" value={normalizeVoiceApiNumber("cfgScaleCaption", selectedVoice.apiCfgScaleCaption)} onChange={(event) => updateApiNumber("apiCfgScaleCaption", "cfgScaleCaption", event.target.value)} /></label>
                      <label><span>話者CFG</span><input type="number" min={VOICE_PROFILE_LIMITS.cfgScaleSpeaker.min} max={VOICE_PROFILE_LIMITS.cfgScaleSpeaker.max} step="0.1" value={normalizeVoiceApiNumber("cfgScaleSpeaker", selectedVoice.apiCfgScaleSpeaker)} onChange={(event) => updateApiNumber("apiCfgScaleSpeaker", "cfgScaleSpeaker", event.target.value)} /></label>
                    </div>
                    <label><span>ポリシー</span><textarea rows="2" maxLength={VOICE_PROFILE_LIMITS.policy} value={selectedVoice.apiPolicy || ""} onChange={(event) => updateSelected({ apiPolicy: event.target.value })} /></label>
                  </>}
                </fieldset>
              </details><ClickHelp label="外部API（VOICEVOX互換）">互換APIへ公開する設定です。通常の生成設定より優先度が低い項目です。</ClickHelp></div>
            </> : <EmptyState>編集するボイスを選択してください。</EmptyState>}
          </section>
        </section>

        <section id="voice-trained-models" className="voice-trained-models"><header><div><span className="eyebrow">TRAINED MODELS</span><div className="heading-with-help"><h2>学習済みボイス</h2><ClickHelp label="学習済みボイス">完了したSpeaker InversionやLoRAを、ファイルパスを探さず登録できます。</ClickHelp></div></div><HardDrives size={28} /></header>{trainedModels.length ? <div className="voice-trained-list">{trainedModels.map((model) => { const method = trainedModelMethod(model); const usage = trainedModelUsage(model, voices); const key = modelKey(model); const collision = method === "speaker_inversion" ? findVoiceNameCollision(voices, model.name) : null; const targetId = targetByModel[key] || selectedVoice?.id || ""; return <article key={key} className={`voice-trained-item ${usage.used ? "used" : ""}`}><div className="voice-trained-icon">{method === "lora" ? <MagicWand size={21} /> : <Waveform size={21} />}</div><div className="voice-trained-copy"><strong>{model.name || "学習済みモデル"}</strong><span>{method === "lora" ? "LoRA" : method === "speaker_inversion" ? "Speaker Inversion" : method || "学習済みモデル"}</span><small>{fileName(trainedModelAssetPath(model))}</small>{usage.used && <em><CheckCircle size={15} weight="fill" />使用中：{voiceDisplayName(usage.voice)}</em>}</div><div className="voice-trained-actions">{method === "speaker_inversion" && <>{collision && !usage.used && <small className="voice-action-warning">同名「{voiceDisplayName(collision)}」があります</small>}<button type="button" className="primary-button" disabled={!supportsSpeaker || usage.used || Boolean(collision) || trainedBusy === key} title={!supportsSpeaker ? capabilityReason("use_speaker_condition") : undefined} onClick={() => useSpeakerModel(model)}>{usage.used ? "使用中" : trainedBusy === key ? "追加中…" : "ボイスとして使う"}</button></>}{method === "lora" && <><select value={targetId} onChange={(event) => setTargetByModel((current) => ({ ...current, [key]: event.target.value }))} aria-label={`${model.name || "LoRA"}の適用先`} disabled={!voices.length}><option value="">適用先を選択</option>{voices.map((voice) => <option key={voice.id} value={voice.id}>{voiceDisplayName(voice)}</option>)}</select><button type="button" className="primary-button" disabled={!supportsLora || !targetId || usage.used || trainedBusy === key} title={!supportsLora ? capabilityReason("supports_lora") : undefined} onClick={() => useLoraModel(model)}>{usage.used ? "使用中" : trainedBusy === key ? "適用中…" : "ボイスに適用"}</button></>}</div></article>; })}</div> : <EmptyState>完了した学習済みモデルはまだありません。</EmptyState>}</section>

        {serverVoiceProfiles.length > 0 && <p className="voice-library-footnote"><UserSound size={16} />サーバーの共有ボイスプロフィール {serverVoiceProfiles.length}件と同期しています。</p>}
      </div>
    </main>
  );
}

export default VoiceWorkspace;
