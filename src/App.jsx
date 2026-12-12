import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowsClockwise,
  Broadcast,
  CaretDown,
  Check,
  Command,
  Cpu,
  DownloadSimple,
  Export,
  FileText,
  FloppyDisk,
  FolderOpen,
  FolderPlus,
  GearSix,
  GraduationCap,
  HardDrive,
  Lightning,
  ListNumbers,
  MagicWand,
  MicrophoneStage,
  PencilSimple,
  Play,
  PlugsConnected,
  Plus,
  Queue,
  Smiley,
  SpeakerHigh,
  SpinnerGap,
  Stop,
  Trash,
  UploadSimple,
  UserSound,
  VideoCamera,
  WarningCircle,
  Waveform,
  X,
} from "@phosphor-icons/react";

import { api, audioUrl } from "./api.js";
import { IrodoriTagTextarea } from "./irodori-tags/IrodoriTagTextarea.jsx";
import { TagWorkspace } from "./irodori-tags/TagWorkspace.jsx";
import { wrapTag } from "./irodori-tags/core.js";
import { GenerationWorkspace, GenerationVoiceSidebar } from "./features/generation/GenerationWorkspace.jsx";
import { ScriptLine } from "./features/generation/ScriptLine.jsx";
import { LineInspector } from "./features/generation/LineInspector.jsx";
import { applyCaptionPreset, unavailableCaptionPresetLibrary, useCaptionPresetLibraries } from "./features/generation/caption-presets.js";
import { DirectorSelectors, DirectorSettings, useDirectorControls } from "./features/generation/DirectorControls.jsx";
import { directorApi } from "./features/generation/director-api.js";
import { CommandPalette } from "./features/generation/CommandPalette.jsx";
import { productionCommandForKey } from "./features/generation/production-commands.js";
import { directorAnnotationFormat, remapInsertedReadings, remapTaggedReadings } from "./features/generation/tagged-readings.js";
import "./features/generation/production-chrome.css";
import {
  appliedReadingFromAnnotation,
  normalizeDetectedAnnotations,
  readingsForRange,
  synthTextForLine,
  validateReadings,
} from "./reading-annotations.js";
import { parseDocumentImport, toImportedText } from "./document-import.js";
import {
  AUDIO_OUTPUT_STORAGE_KEY,
  normalizeAudioOutputs,
  parseAudioOutputPreference,
} from "./audio-output.js";
import {
  createDefaultProject,
  createDefaultVoice,
  createLine,
  DEFAULT_PARAMS,
  formatDuration,
  hydrateProject,
  QUALITY_PRESETS,
  meanflowQualityPresets,
  uid,
} from "./defaults.js";
import {
  DRAMA3_ENGINE,
  IRODORI_ENGINE,
  buildSynthesisPayload,
  engineForCatalogEntry,
  engineForVoice,
  isDrama3CatalogEntry,
  isDrama3Voice,
  voiceSeedForEngine,
} from "./drama3.js";
import {
  CAPTION_PRESETS,
  EMOJI_PALETTE,
  FEATURED_EMOJI,
  insertAtSelection,
} from "./emoji-data.js";
import {
  audioFilesForLine,
  audioFilesForProject,
  duplicateLine,
  estimatedProjectSeconds,
  appendLineTake,
  removedAudioFiles,
  nextCandidateSeeds,
  selectLineTake,
  splitImportedText,
  synthesisErrorState,
  synthesisInputKey,
  updateLine,
} from "./project-state.js";
import {
  playbackFailureMessage,
  shouldRetryWithSystemOutput,
  SILENT_PLAYBACK_PRIMER,
} from "./playback.js";
import {
  mergeVoiceLibrary,
  voiceFingerprint,
  voiceProfileToVoice,
  voicePersistenceError,
  voiceToProfilePayload,
  VOICE_COLORS,
} from "./voice-library.js";
import { planLiveSegments, runLiveSegmentPipeline } from "./features/live/live-synthesis.js";
import { waitForSynthesisJob } from "./synthesis-jobs.js";
import { TrainingWorkspace } from "./features/training/TrainingWorkspace.jsx";
import { VoiceWorkspace } from "./features/voices/VoiceWorkspace.jsx";
import { VoiceThumbnail } from "./components/VoiceThumbnail.jsx";
import {
  findVoiceUsingAsset,
  mapLoraModelToVoice,
  mapSpeakerInversionModel,
  normalizeAssetPath,
  trainedModelAssetPath,
  trainedModelMethod,
} from "./features/voices/voice-model-mapping.js";
import {
  LEARNING_DATASET_STORAGE_KEY,
  resolveLearningDatasetId,
} from "./learning-datasets.js";
import {
  ClickHelp,
  ConfirmDialog,
  IconButton,
  Modal,
  NameDialog,
  VoiceSelect,
} from "./components/StudioUI.jsx";
import { SortableList } from "./components/SortableList.jsx";
import { BackendManager } from "./components/BackendManager.jsx";
import { BackendDiagnostics } from "./components/BackendDiagnostics.jsx";
import { ModelManagerPanel } from "./components/ModelManagerPanel.jsx";

const STORAGE_KEY = "irodori-studio-project-v1";
const JOB_RECONNECT_MESSAGE = "通信が途切れました。生成状況の再取得を待っています";
const PLAYBACK_VOLUME_KEY = "irodori-studio-playback-volume-v2";

// A save can overlap with a user edit.  Keep the server response as the
// canonical source for fields that were part of the request, but do not let a
// stale response overwrite fields changed while the request was in flight.
const PROFILE_PAYLOAD_TO_VOICE_FIELD = Object.freeze({
  profile_id: "apiProfileId",
  display_order: "apiOrder",
  name: "name",
  style_name: "apiStyleName",
  enabled: "apiEnabled",
  source_type: "sourceType",
  ref_embed: "refEmbed",
  ref_wavs: "refWavs",
  lora_adapter: "loraAdapter",
  default_caption: "defaultCaption",
  speed: "apiSpeed",
  num_steps: "apiNumSteps",
  cfg_scale_text: "apiCfgScaleText",
  cfg_scale_caption: "apiCfgScaleCaption",
  cfg_scale_speaker: "apiCfgScaleSpeaker",
  policy: "apiPolicy",
  engine: "engine",
  drama_model: "dramaModel",
  drama_voice: "dramaVoice",
  reference_transcripts: "referenceTranscripts",
  drama_references: "dramaReferences",
  drama_tags: "dramaTags",
  temperature: "dramaTemperature",
  top_k: "dramaTopK",
  top_p: "dramaTopP",
});

function canonicalizeSavedVoice(profile, requestedVoice, currentVoice, index) {
  const requestedPayload = voiceToProfilePayload(requestedVoice);
  const currentPayload = voiceToProfilePayload(currentVoice);
  const serverVoice = voiceProfileToVoice(profile, requestedVoice, index);
  const nextVoice = voiceProfileToVoice(profile, currentVoice, index);

  if (JSON.stringify(requestedPayload.seed) !== JSON.stringify(currentPayload.seed)) {
    nextVoice[isDrama3Voice(currentVoice) ? "dramaSeed" : "apiSeed"] = isDrama3Voice(currentVoice)
      ? currentVoice.dramaSeed
      : currentVoice.apiSeed;
  }

  for (const [payloadField, voiceField] of Object.entries(PROFILE_PAYLOAD_TO_VOICE_FIELD)) {
    if (JSON.stringify(requestedPayload[payloadField]) === JSON.stringify(currentPayload[payloadField])) continue;
    // This field changed while the request was in flight.  Preserve the
    // user's current edit; the fingerprint below deliberately remains the
    // server-saved fingerprint so autosave schedules a follow-up request.
    nextVoice[voiceField] = currentVoice[voiceField];
  }

  return { nextVoice, serverVoice };
}

function findCatalogEntry(entries, settings) {
  return entries.find((entry) => (
    entry.id === settings.checkpoint
    || entry.source === settings.checkpoint
    || (entry.hf_source && entry.hf_source === settings.checkpoint)
    || (entry.path && entry.path === settings.localPath)
    || (entry.installed && entry.path && entry.path === settings.checkpoint)
  ));
}

function nextAvailableProjectName(projects, currentTitle = "") {
  const base = "新しい音声プロジェクト";
  const names = new Set([
    currentTitle,
    ...projects.map((item) => item.name),
  ].map((name) => String(name || "").trim()).filter(Boolean));
  if (!names.has(base)) return base;
  let index = 2;
  while (names.has(`${base} ${index}`)) index += 1;
  return `${base} ${index}`;
}

function loadPlaybackVolume() {
  const raw = localStorage.getItem(PLAYBACK_VOLUME_KEY);
  if (raw === null) return 80;
  try {
    const stored = Number(JSON.parse(raw)?.value);
    return Number.isFinite(stored) && stored >= 0 && stored <= 100 ? stored : 80;
  } catch {
    return 80;
  }
}

function loadLocalProject() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? hydrateProject(JSON.parse(raw)) : createDefaultProject();
  } catch {
    return createDefaultProject();
  }
}

function EmojiPicker({ picker, expanded, onExpandedChange, onSelect, onClose }) {
  if (!picker) return null;
  const items = expanded ? EMOJI_PALETTE : FEATURED_EMOJI;
  return (
    <div className="emoji-picker-layer" role="presentation" onMouseDown={onClose}>
      <section
        className="emoji-picker-popover"
        role="dialog"
        aria-label="演技記号を選択"
        style={picker.position}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header>
          <div><Smiley size={21} /><span><strong>演技記号</strong><small>カーソル位置へ挿入</small></span></div>
          <IconButton label="閉じる" onClick={onClose}><X size={18} /></IconButton>
        </header>
        <div className="emoji-picker-grid">
          {items.map((item) => (
            <button
              type="button"
              key={item.emoji}
              className="emoji-choice"
              title={`${item.label}：${item.description}`}
              aria-label={`${item.label}：${item.description}`}
              onClick={() => onSelect(item.emoji)}
            >
              <span>{item.emoji}</span><small>{item.label}</small>
            </button>
          ))}
        </div>
        <footer>
          <span>{expanded ? `全${EMOJI_PALETTE.length}種類` : "よく使う演技"}</span>
          <button type="button" onClick={() => onExpandedChange(!expanded)}>
            {expanded ? "よく使うものだけ" : `すべて表示（${EMOJI_PALETTE.length}）`}
          </button>
        </footer>
      </section>
    </div>
  );
}

function CaptionPresetButtons({ value, onChange, disabled = false }) {
  return (
    <div className="caption-presets" aria-label="演技プリセット">
      <span>演技プリセット</span>
      <div>
        {CAPTION_PRESETS.map((preset) => (
          <button
            type="button"
            key={preset.id}
            className={value === preset.caption ? "active" : ""}
            title={preset.caption}
            aria-pressed={value === preset.caption}
            disabled={disabled}
            onClick={() => onChange(preset.caption)}
          >{preset.label}</button>
        ))}
        <button type="button" className={!value ? "active clear" : "clear"} disabled={disabled} onClick={() => onChange("")}>指定なし</button>
      </div>
    </div>
  );
}

function PlaybackVolumeControl({ value, onChange }) {
  return (
    <label className="playback-volume">
      <SpeakerHigh size={19} aria-hidden="true" />
      <input
        type="range"
        min="0"
        max="100"
        step="1"
        value={value}
        aria-label="再生音量"
        aria-valuetext={`${value}%`}
        onChange={(event) => onChange(Number(event.target.value))}
      />
      <output>{value}%</output>
    </label>
  );
}

function AudioOutputControl({ devices, value, status, onChange }) {
  const busy = status === "requesting" || status === "switching";
  const locked = status === "locked-default" || status === "unsupported";
  return (
    <div className={`audio-output-control ${locked ? "locked" : ""}`}>
      <PlugsConnected size={19} aria-hidden="true" />
      <label>
        <select
          value={value}
          aria-label="再生音声の出力先"
          onChange={(event) => onChange(event.target.value)}
          disabled={busy || locked}
          title={locked ? "音声デバイスへのアクセスが許可されていないため、システム既定を使用します" : undefined}
        >
          {devices.map((device) => (
            <option key={device.deviceId || "system-default"} value={device.deviceId}>{device.label}</option>
          ))}
        </select>
      </label>
    </div>
  );
}

function PlaybackAudioControls({
  devices,
  outputDeviceId,
  outputStatus,
  onOutputChange,
  volume,
  onVolumeChange,
}) {
  return (
    <>
      <AudioOutputControl
        devices={devices}
        value={outputDeviceId}
        status={outputStatus}
        onChange={onOutputChange}
      />
      <PlaybackVolumeControl value={volume} onChange={onVolumeChange} />
    </>
  );
}

function App() {
  const [project, setProject] = useState(loadLocalProject);
  const [selectedLineId, setSelectedLineId] = useState(() => project.lines[0]?.id || null);
  const [view, setView] = useState("script");
  const [trainingMode, setTrainingMode] = useState("overview");
  const [recorderRecording, setRecorderRecording] = useState(false);
  const [learningDatasetId, setLearningDatasetId] = useState(() => (
    localStorage.getItem(LEARNING_DATASET_STORAGE_KEY) || ""
  ));
  const [model, setModel] = useState({ loaded: false });
  const [bootstrap, setBootstrap] = useState(null);
  const [modelCatalog, setModelCatalog] = useState([]);
  const [trainedModels, setTrainedModels] = useState([]);
  const [modelSettings, setModelSettings] = useState({
    engine: IRODORI_ENGINE,
    checkpoint: "",
    localPath: "",
    modelDevice: "cuda",
    modelPrecision: "bf16",
    codecDevice: "cuda",
    codecPrecision: "bf16",
  });
  const [drama3RuntimePath, setDrama3RuntimePath] = useState("");
  const [connection, setConnection] = useState("connecting");
  const [modelLoading, setModelLoading] = useState(false);
  const [backendBusy, setBackendBusy] = useState(false);
  const [diagnostics, setDiagnostics] = useState(null);
  const [queueCount, setQueueCount] = useState(0);
  const [speakingLineId, setSpeakingLineId] = useState(null);
  const [sequenceActive, setSequenceActive] = useState(false);
  const [toast, setToast] = useState(null);
  const [activeModal, setActiveModal] = useState(null);
  const [savedProject, setSavedProject] = useState(null);
  const [projectSaving, setProjectSaving] = useState(false);
  const [directorJobs, setDirectorJobs] = useState({});
  const [addVoiceOnOpen, setAddVoiceOnOpen] = useState(false);
  const [selectedVoiceId, setSelectedVoiceId] = useState(project.voices[0]?.id || null);
  const [importText, setImportText] = useState("");
  const [importPreview, setImportPreview] = useState(null);
  const [importFileBusy, setImportFileBusy] = useState(false);
  const [savedProjects, setSavedProjects] = useState([]);
  const [newProjectName, setNewProjectName] = useState("");
  const [projectBusy, setProjectBusy] = useState(false);
  const [activeProjectName, setActiveProjectName] = useState(project.title);
  const [projectRenameTarget, setProjectRenameTarget] = useState(null);
  const [projectRenameName, setProjectRenameName] = useState("");
  const [projectDeleteTarget, setProjectDeleteTarget] = useState(null);
  const [exportBusy, setExportBusy] = useState(false);
  const [liveInput, setLiveInput] = useState("");
  const [liveReadings, setLiveReadings] = useState([]);
  const [liveCaption, setLiveCaption] = useState("");
  const [liveItems, setLiveItems] = useState([]);
  const [liveVoiceId, setLiveVoiceId] = useState(project.voices[0]?.id || null);
  const [livePreset, setLivePreset] = useState("live");
  const [playbackVolume, setPlaybackVolume] = useState(loadPlaybackVolume);
  const [audioOutputPreference, setAudioOutputPreference] = useState(() => (
    parseAudioOutputPreference(localStorage.getItem(AUDIO_OUTPUT_STORAGE_KEY))
  ));
  const [audioOutputs, setAudioOutputs] = useState(() => normalizeAudioOutputs());
  const [audioOutputStatus, setAudioOutputStatus] = useState("checking");
  const [serverVoiceProfiles, setServerVoiceProfiles] = useState([]);
  const [voiceLibraryReady, setVoiceLibraryReady] = useState(false);
  const [voiceSaveState, setVoiceSaveState] = useState({ status: "loading", message: "ライブラリを読み込み中" });
  const [voiceDeleteBusy, setVoiceDeleteBusy] = useState(false);
  const [emojiPicker, setEmojiPicker] = useState(null);
  const [emojiExpanded, setEmojiExpanded] = useState(false);
  const [annotationTarget, setAnnotationTarget] = useState(null);
  const [annotationDetected, setAnnotationDetected] = useState([]);
  const [annotationChoices, setAnnotationChoices] = useState({});
  const [annotationBusy, setAnnotationBusy] = useState(false);
  const [readerToken, setReaderToken] = useState(null);
  const [readerCurrentToken, setReaderCurrentToken] = useState("");
  const [readerAuthBusy, setReaderAuthBusy] = useState(false);

  const projectRef = useRef(project);
  const projectSessionRef = useRef(0);
  const projectSaveRef = useRef(null);
  const activeProjectNameRef = useRef(activeProjectName);
  const audioRef = useRef(null);
  const cancelPlaybackRef = useRef(null);
  const playbackPrimedRef = useRef(false);
  const sequenceTokenRef = useRef(0);
  const sequenceLineRef = useRef(null);
  const productionAudioRef = useRef(null);
  const generationPromisesRef = useRef(new Map());
  const generationCancelsRef = useRef(new Map());
  const directorRequestsRef = useRef(new Map());
  const directorModelRef = useRef(model);
  directorModelRef.current = model;
  const externalEditsRef = useRef(new Map());
  const lineRevisionsRef = useRef(new Map());
  const liveQueueRef = useRef([]);
  const livePumpingRef = useRef(false);
  const liveGenerationTokenRef = useRef(0);
  const lineTextRefs = useRef(new Map());
  const liveTextRef = useRef(null);
  const textSelectionRef = useRef(new Map());
  const audioOutputInitializedRef = useRef(false);
  const voiceSaveTimerRef = useRef(null);
  const voiceSaveInFlightRef = useRef(false);
  const voiceSaveQueuedRef = useRef(false);
  const savedVoiceFingerprintsRef = useRef(new Map());
  const director = useDirectorControls();
  const presetLibraries = useCaptionPresetLibraries(project.voices.map((voice) => voice.apiProfileId));

  const selectedLine = useMemo(
    () => project.lines.find((line) => line.id === selectedLineId) || project.lines[0] || null,
    [project.lines, selectedLineId],
  );
  const selectedVoice = useMemo(
    () => project.voices.find((voice) => voice.id === selectedVoiceId) || project.voices[0],
    [project.voices, selectedVoiceId],
  );
  const generationVoice = useMemo(
    () => project.voices.find((voice) => voice.id === selectedLine?.voiceId) || selectedVoice,
    [project.voices, selectedLine?.voiceId, selectedVoice],
  );
  const selectedLineVoice = generationVoice;
  const defaultVoiceId = project.voices.some((voice) => voice.id === project.defaultVoiceId) ? project.defaultVoiceId : "";
  const productionLines = project.lines.filter((line) => line.text.trim());
  const staleOrMissing = productionLines.filter((line) => !line.audioFile || line.stale);
  const generatedCount = productionLines.length - staleOrMissing.length;
  const canGenerateVoice = (voice) => model.loaded || isDrama3Voice(voice);
  const canGenerateMissing = staleOrMissing.length > 0 && staleOrMissing.every((line) => (
    canGenerateVoice(project.voices.find((voice) => voice.id === line.voiceId) || project.voices[0])
  ));
  const canGenerateLive = canGenerateVoice(project.voices.find((voice) => voice.id === liveVoiceId));

  const notify = useCallback((message, tone = "normal") => {
    setToast({ message, tone, id: Date.now() });
  }, []);

  const updatePlaybackVolume = useCallback((value) => {
    setPlaybackVolume(value);
    localStorage.setItem(PLAYBACK_VOLUME_KEY, JSON.stringify({ value }));
  }, []);

  const rememberAudioOutput = useCallback((device) => {
    const preference = {
      deviceId: device?.deviceId || "",
      label: device?.label?.trim() || (device?.deviceId ? "選択した音声出力" : "システム既定"),
      configured: true,
    };
    setAudioOutputPreference(preference);
    localStorage.setItem(AUDIO_OUTPUT_STORAGE_KEY, JSON.stringify({
      deviceId: preference.deviceId,
      label: preference.label,
    }));
    return preference;
  }, []);

  const applyAudioOutput = useCallback(async (deviceId) => {
    const audio = audioRef.current;
    if (!audio || typeof audio.setSinkId !== "function") {
      if (deviceId) throw new Error("このブラウザーは音声出力先の切り替えに対応していません");
      return;
    }
    await audio.setSinkId(deviceId);
  }, []);

  const refreshAudioOutputs = useCallback(async (selectedDevice = null) => {
    if (!navigator.mediaDevices?.enumerateDevices) {
      setAudioOutputs(normalizeAudioOutputs([], selectedDevice));
      return [];
    }
    const devices = await navigator.mediaDevices.enumerateDevices();
    const normalized = normalizeAudioOutputs(devices, selectedDevice);
    setAudioOutputs(normalized);
    return normalized;
  }, []);

  const chooseAudioOutput = useCallback(async (deviceId) => {
    const device = audioOutputs.find((item) => item.deviceId === deviceId) || {
      deviceId: "",
      label: "システム既定",
    };
    setAudioOutputStatus("switching");
    try {
      await applyAudioOutput(device.deviceId);
      rememberAudioOutput(device);
      setAudioOutputStatus("ready");
      notify(`${device.label}へ再生音声を出力します`, "success");
    } catch (error) {
      await applyAudioOutput("");
      rememberAudioOutput({ deviceId: "", label: "システム既定" });
      setAudioOutputs(normalizeAudioOutputs());
      setAudioOutputStatus("locked-default");
      notify(error.message || "出力デバイスを切り替えられないため、システム既定へ戻しました", "error");
    }
  }, [applyAudioOutput, audioOutputs, notify, rememberAudioOutput]);

  useEffect(() => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...project, updatedAt: new Date().toISOString() }));
  }, [project]);

  useEffect(() => {
    if (audioRef.current) audioRef.current.volume = playbackVolume / 100;
  }, [playbackVolume]);

  useEffect(() => {
    if (audioOutputInitializedRef.current) return undefined;
    audioOutputInitializedRef.current = true;
    let cancelled = false;
    const initialize = async () => {
      const supported = Boolean(
        navigator.mediaDevices?.enumerateDevices
        && navigator.mediaDevices?.getUserMedia
        && typeof audioRef.current?.setSinkId === "function"
      );
      if (!supported) {
        if (!cancelled) {
          await applyAudioOutput("");
          rememberAudioOutput({ deviceId: "", label: "システム既定" });
          setAudioOutputs(normalizeAudioOutputs());
          setAudioOutputStatus("unsupported");
        }
        return;
      }
      try {
        setAudioOutputStatus("requesting");
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
        stream.getTracks().forEach((track) => track.stop());
        const devices = await refreshAudioOutputs(audioOutputPreference.deviceId ? {
          kind: "audiooutput",
          deviceId: audioOutputPreference.deviceId,
          label: audioOutputPreference.label,
        } : null);
        if (
          audioOutputPreference.deviceId
          && devices.some((device) => device.deviceId === audioOutputPreference.deviceId)
        ) {
          await applyAudioOutput(audioOutputPreference.deviceId);
        } else {
          await applyAudioOutput("");
          rememberAudioOutput({ deviceId: "", label: "システム既定" });
        }
        if (!cancelled) setAudioOutputStatus("ready");
      } catch {
        await applyAudioOutput("");
        rememberAudioOutput({ deviceId: "", label: "システム既定" });
        setAudioOutputs(normalizeAudioOutputs());
        if (!cancelled) setAudioOutputStatus("locked-default");
      }
    };
    initialize();
    return () => { cancelled = true; };
  }, [applyAudioOutput, audioOutputPreference, refreshAudioOutputs]);

  useEffect(() => {
    if (!navigator.mediaDevices?.addEventListener) return undefined;
    const handleDeviceChange = async () => {
      try {
        const devices = await refreshAudioOutputs();
        if (
          audioOutputPreference.deviceId
          && !devices.some((device) => device.deviceId === audioOutputPreference.deviceId)
        ) {
          await applyAudioOutput("");
          rememberAudioOutput({ deviceId: "", label: "システム既定" });
          notify("選択中の出力デバイスが外れたため、システム既定へ戻しました");
        }
      } catch {
        // Keep the current sink if device enumeration is temporarily unavailable.
      }
    };
    navigator.mediaDevices.addEventListener("devicechange", handleDeviceChange);
    return () => navigator.mediaDevices.removeEventListener("devicechange", handleDeviceChange);
  }, [applyAudioOutput, audioOutputPreference.deviceId, notify, refreshAudioOutputs, rememberAudioOutput]);

  useEffect(() => {
    const timer = toast ? window.setTimeout(() => setToast(null), 3600) : null;
    return () => timer && window.clearTimeout(timer);
  }, [toast]);

  useEffect(() => {
    if (learningDatasetId) localStorage.setItem(LEARNING_DATASET_STORAGE_KEY, learningDatasetId);
    else localStorage.removeItem(LEARNING_DATASET_STORAGE_KEY);
  }, [learningDatasetId]);

  useEffect(() => {
    let cancelled = false;
    api.bootstrap()
      .then((data) => {
        if (cancelled) return;
        setBootstrap(data);
        setModelCatalog(data.model_catalog || []);
        setTrainedModels(data.trained_models || []);
        setLearningDatasetId((current) => resolveLearningDatasetId(data.recording_datasets || [], current));
        const profiles = data.voice_profiles || [];
        const mergedProject = mergeVoiceLibrary(projectRef.current, profiles);
        projectRef.current = mergedProject;
        setProject(mergedProject);
        setServerVoiceProfiles(profiles);
        savedVoiceFingerprintsRef.current = new Map(
          mergedProject.voices
            .filter((voice) => voice.apiProfileId)
            .map((voice) => [voice.id, voiceFingerprint(voice)]),
        );
        setVoiceLibraryReady(true);
        setVoiceSaveState({ status: "saved", message: "すべての変更を保存済み" });
        setModel(data.model || { loaded: false });
        const selection = data.studio_config?.modelSelection || {};
        setDrama3RuntimePath(
          String(
            data.studio_config?.drama3RuntimePath
              || data.studio_config?.drama3_runtime_path
              || selection.drama3RuntimePath
              || selection.drama3_runtime_path
              || "",
          ).trim(),
        );
        const checkpointPath = String(selection.checkpointPath || "").trim();
        const isLocalCheckpoint = selection.source === "local"
          || checkpointPath.endsWith(".pt")
          || checkpointPath.endsWith(".safetensors");
        const localPath = isLocalCheckpoint ? checkpointPath : "";
        const defaultCheckpoint = localPath
          || selection.repoId
          || selection.model
          || selection.checkpoint
          || data.default_checkpoint
          || "";
        const defaultDevice = selection.modelDevice || data.default_device || "cuda";
        const defaultCodecDevice = selection.codecDevice || data.default_device || "cuda";
        const catalog = data.model_catalog || [];
        setModelSettings((current) => {
          const configuredCheckpoint = current.checkpoint || defaultCheckpoint;
          const configuredLocalPath = current.localPath || localPath;
          const catalogEntry = catalog.find((entry) => (
            entry.id === configuredCheckpoint
            || entry.source === configuredCheckpoint
            || entry.hf_source === configuredCheckpoint
            || (entry.path && entry.path === configuredLocalPath)
          ));
          const catalogCheckpoint = catalogEntry?.source || configuredCheckpoint;
          const catalogLocalPath = catalogEntry?.installed ? (catalogEntry.path || "") : "";
          return {
            ...current,
            engine: selection.engine
              || selection.modelEngine
              || selection.model_engine
              || data.model?.engine
              || (catalogEntry ? engineForCatalogEntry(catalogEntry) : current.engine || IRODORI_ENGINE),
            checkpoint: catalogEntry ? catalogCheckpoint : configuredCheckpoint,
            localPath: catalogEntry ? catalogLocalPath : configuredLocalPath,
            modelDevice: selection.modelDevice || defaultDevice,
            codecDevice: selection.codecDevice || defaultCodecDevice,
            modelPrecision: selection.modelPrecision || (data.precisions?.[defaultDevice]?.includes("bf16") ? "bf16" : "fp32"),
            codecPrecision: selection.codecPrecision || (data.precisions?.[defaultCodecDevice]?.includes("bf16") ? "bf16" : "fp32"),
          };
        });
        setConnection("online");
        if (data.setup_required) {
          window.setTimeout(() => setActiveModal("settings"), 0);
          notify("Irodori-TTS バックエンドをインストールしてください", "info");
        }
      })
      .catch(() => setConnection("offline"));
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (!bootstrap) return undefined;
    const timer = window.setInterval(() => {
      api.modelStatus().then((status) => {
        setModel(status);
        setConnection("online");
      }).catch(() => setConnection("offline"));
    }, 3000);
    return () => window.clearInterval(timer);
  }, [bootstrap]);

  useEffect(() => {
    if (view !== "voices" || connection !== "online") return undefined;
    let cancelled = false;
    api.trainedModels()
      .then((models) => { if (!cancelled) setTrainedModels(models || []); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [connection, view]);

  const mutateProject = useCallback((recipe) => {
    const current = projectRef.current;
    const next = typeof recipe === "function" ? recipe(current) : { ...current, ...recipe };
    if (next === current) return;
    projectRef.current = { ...next, updatedAt: new Date().toISOString() };
    setProject(projectRef.current);
  }, []);

  const persistVoiceLibrary = useCallback(async ({ announce = false } = {}) => {
    if (!voiceLibraryReady || connection !== "online") return;
    if (voiceSaveInFlightRef.current) {
      voiceSaveQueuedRef.current = true;
      return;
    }
    voiceSaveInFlightRef.current = true;
    setVoiceSaveState({ status: "saving", message: "ボイス設定を保存中…" });
    const validationErrors = [];
    try {
      const snapshot = projectRef.current.voices;
      for (const voice of snapshot) {
        const validationError = voicePersistenceError(voice);
        if (validationError) {
          validationErrors.push(`${voice.name || "名称未設定"}: ${validationError}`);
          continue;
        }
        const fingerprint = voiceFingerprint(voice);
        if (
          voice.apiProfileId
          && savedVoiceFingerprintsRef.current.get(voice.id) === fingerprint
        ) continue;

        const profile = await api.saveVoiceProfile(voiceToProfilePayload(voice));
        mutateProject((current) => {
          const index = current.voices.findIndex((item) => item.id === voice.id);
          if (index < 0) return current;
          // The server owns profile IDs, style IDs, ordering and API values;
          // canonicalize its response while retaining the frontend identity
          // and color chosen for this project voice.  If the user edited the
          // voice during the request, only unchanged fields take the response;
          // changed fields remain dirty and are saved by the next autosave.
          const existingVoice = current.voices[index];
          const { nextVoice: canonicalVoice, serverVoice } = canonicalizeSavedVoice(
            profile,
            voice,
            existingVoice,
            index,
          );
          const next = {
            ...current,
            voices: current.voices.map((item, itemIndex) => (
              itemIndex === index ? canonicalVoice : item
            )),
          };
          // Store the fingerprint of the canonical server response, not the
          // merged current state.  When a concurrent edit was preserved above,
          // this mismatch intentionally queues a follow-up save instead of
          // falsely marking the newer edit as persisted.
          savedVoiceFingerprintsRef.current.set(serverVoice.id, voiceFingerprint(serverVoice));
          return next;
        });
        setServerVoiceProfiles((current) => [
          ...current.filter((item) => item.profile_id !== profile.profile_id),
          profile,
        ].sort((a, b) => (a.display_order ?? a.style_id) - (b.display_order ?? b.style_id)));
      }

      if (validationErrors.length) {
        const message = validationErrors[0];
        setVoiceSaveState({ status: "error", message });
        if (announce) notify(message, "error");
      } else {
        setVoiceSaveState({ status: "saved", message: "すべての変更を保存済み" });
        if (announce) notify("ボイスライブラリを保存しました", "success");
      }
    } catch (error) {
      setVoiceSaveState({ status: "error", message: error.message });
      if (announce) notify(error.message, "error");
    } finally {
      voiceSaveInFlightRef.current = false;
      if (voiceSaveQueuedRef.current) {
        voiceSaveQueuedRef.current = false;
        window.setTimeout(() => persistVoiceLibrary(), 0);
      }
    }
  }, [connection, mutateProject, notify, voiceLibraryReady]);

  useEffect(() => {
    if (!voiceLibraryReady || connection !== "online") return undefined;
    window.clearTimeout(voiceSaveTimerRef.current);
    setVoiceSaveState({ status: "pending", message: "変更を保存します…" });
    voiceSaveTimerRef.current = window.setTimeout(() => persistVoiceLibrary(), 700);
    return () => window.clearTimeout(voiceSaveTimerRef.current);
  }, [connection, persistVoiceLibrary, project.voices, voiceLibraryReady]);

  const commitVoiceOrder = useCallback((voices) => {
    const ordered = voices.map((voice, index) => ({ ...voice, apiOrder: index }));
    const next = {
      ...projectRef.current,
      voices: ordered,
      updatedAt: new Date().toISOString(),
    };
    projectRef.current = next;
    setProject(next);
    window.clearTimeout(voiceSaveTimerRef.current);
    setVoiceSaveState({ status: "pending", message: "並び順を保存します…" });
    window.setTimeout(() => persistVoiceLibrary(), 0);
  }, [persistVoiceLibrary]);


  const deleteVoiceById = useCallback(async (voiceId = selectedVoiceId) => {
    const target = projectRef.current.voices.find((voice) => voice.id === voiceId);
    if (!target || projectRef.current.voices.length <= 1 || voiceDeleteBusy) return;
    setVoiceDeleteBusy(true);
    try {
      if (target.apiProfileId) await api.deleteVoiceProfile(target.apiProfileId);
      const replacementId = projectRef.current.voices.find((voice) => voice.id !== target.id)?.id;
      savedVoiceFingerprintsRef.current.delete(target.id);
      setServerVoiceProfiles((current) => current.filter((item) => item.profile_id !== target.apiProfileId));
      mutateProject((current) => ({
        ...current,
        voices: current.voices.filter((voice) => voice.id !== target.id),
        lines: current.lines.map((line) => line.voiceId === target.id
          ? updateLine([line], line.id, { voiceId: replacementId })[0]
          : line),
      }));
      setSelectedVoiceId(replacementId);
      setLiveVoiceId((current) => current === target.id ? replacementId : current);
      notify("ボイスをライブラリから削除しました", "success");
    } catch (error) {
      notify(error.message, "error");
    } finally {
      setVoiceDeleteBusy(false);
    }
  }, [mutateProject, notify, selectedVoiceId, voiceDeleteBusy]);

  const openVoiceLibrary = useCallback((voiceId = null) => {
    if (recorderRecording) return;
    if (voiceId) setSelectedVoiceId(voiceId);
    setAddVoiceOnOpen(false);
    setActiveModal(null);
    setView("voices");
  }, [recorderRecording]);

  const createVoice = useCallback(async (payload = {}) => {
    const name = String(payload.name || "").trim();
    if (!name) throw new Error("ボイス名を入力してください");
    if (projectRef.current.voices.some((voice) => voice.name.trim().toLocaleLowerCase("ja-JP") === name.toLocaleLowerCase("ja-JP"))) {
      throw new Error("同じ名前のボイスがすでにあります");
    }
    const voice = createDefaultVoice({
      id: uid("voice"),
      name,
      color: VOICE_COLORS[projectRef.current.voices.length % VOICE_COLORS.length],
      sourceType: payload.sourceType || "none",
      engine: payload.engine || (payload.sourceType === "drama3" ? DRAMA3_ENGINE : IRODORI_ENGINE),
      dramaMode: payload.dramaMode || "none",
      apiOrder: projectRef.current.voices.length,
      refEmbed: payload.refEmbed || "",
      refWavs: Array.isArray(payload.refWavs) ? payload.refWavs.filter(Boolean) : [],
      dramaModel: payload.dramaModel,
      dramaVoice: payload.dramaVoice || "none",
      dramaReferences: Array.isArray(payload.dramaReferences) ? payload.dramaReferences : [],
      referenceTranscripts: Array.isArray(payload.referenceTranscripts) ? payload.referenceTranscripts : [],
      loraAdapter: payload.loraAdapter || "",
      defaultCaption: payload.defaultCaption || "",
      dramaVoicePath: payload.dramaVoicePath || "",
      dramaRefTranscript: payload.dramaRefTranscript || "",
      dramaTags: payload.dramaTags || "",
      dramaTemperature: payload.dramaTemperature,
      dramaTopK: payload.dramaTopK,
      dramaTopP: payload.dramaTopP,
      dramaSeed: payload.dramaSeed,
    });
    mutateProject((current) => ({ ...current, voices: [...current.voices, voice] }));
    setSelectedVoiceId(voice.id);
    return voice;
  }, [mutateProject]);

  const updateVoiceById = useCallback((voiceId, patch) => {
    mutateProject((current) => {
      const voice = current.voices.find((item) => item.id === voiceId);
      if (!voice) return current;
      const next = { ...voice, ...patch };
      return {
        ...current,
        voices: current.voices.map((item) => item === voice ? next : item),
        lines: current.lines.map((line) => (
          line.voiceId === voiceId && line.audioFile
            && synthesisInputKey(line, voice) !== synthesisInputKey(line, next)
            ? updateLine([line], line.id, {})[0]
            : line
        )),
      };
    });
  }, [mutateProject]);

  const changeVoiceThumbnail = useCallback(async (voiceId, sourcePath) => {
    const voice = projectRef.current.voices.find((item) => item.id === voiceId);
    if (!voice?.apiProfileId) throw new Error("先にボイスを保存してください");
    const saved = sourcePath
      ? await api.setVoiceThumbnail(voice.apiProfileId, sourcePath)
      : await api.clearVoiceThumbnail(voice.apiProfileId);

    // This endpoint modifies image metadata only; do not let a response
    // overwrite unrelated voice edits that may still be auto-saving.
    mutateProject((current) => ({
      ...current,
      voices: current.voices.map((item) => item.apiProfileId === saved.profile_id ? {
        ...item,
        thumbnailPath: saved.thumbnail_path || "",
        thumbnailRevision: saved.updated_at || "",
      } : item),
    }));
    setServerVoiceProfiles((current) => current.map((profile) => (
      profile.profile_id === saved.profile_id ? saved : profile
    )));
    notify(sourcePath ? "サムネイルを設定しました" : "サムネイルを削除しました", "success");
  }, [mutateProject, notify]);

  const renameVoiceById = useCallback((voiceId, name) => {
    const nextName = String(name || "").trim();
    if (!nextName) return;
    if (projectRef.current.voices.some((voice) => voice.id !== voiceId && voice.name.trim().toLocaleLowerCase("ja-JP") === nextName.toLocaleLowerCase("ja-JP"))) {
      notify("同じ名前のボイスがすでにあります", "error");
      return;
    }
    updateVoiceById(voiceId, { name: nextName });
    notify(`ボイス名を「${nextName}」へ変更しました`, "success");
  }, [notify, updateVoiceById]);

  const useTrainedSpeakerModel = useCallback((trainedModel) => {
    if (trainedModelMethod(trainedModel) !== "speaker_inversion") {
      notify("Speaker Inversionモデルを選択してください", "error");
      return;
    }
    const assetPath = trainedModelAssetPath(trainedModel);
    const currentVoices = projectRef.current.voices || [];
    const existing = findVoiceUsingAsset(currentVoices, assetPath, "speaker_inversion");
    if (existing) {
      setSelectedVoiceId(existing.id);
      openVoiceLibrary(existing.id);
      notify(`「${existing.name}」でこの学習済みモデルを使用中です`, "info");
      return;
    }
    const modelName = String(trainedModel?.name || "学習済みボイス").trim().toLocaleLowerCase("ja-JP");
    const nameCollision = currentVoices.find((voice) => String(voice.name || "").trim().toLocaleLowerCase("ja-JP") === modelName);
    if (nameCollision) {
      setSelectedVoiceId(nameCollision.id);
      openVoiceLibrary(nameCollision.id);
      notify(`同名のボイス「${nameCollision.name}」があるため追加できません`, "error");
      return;
    }
    let voice;
    try {
      voice = mapSpeakerInversionModel(trainedModel, {
        existingVoices: currentVoices,
      });
    } catch (error) {
      notify(error.message, "error");
      return;
    }
    mutateProject((current) => ({ ...current, voices: [...current.voices, voice] }));
    setTrainedModels((current) => current.some((item) => item.id === trainedModel?.id) ? current : [...current, trainedModel]);
    setSelectedVoiceId(voice.id);
    openVoiceLibrary(voice.id);
    notify(`「${voice.name}」をボイスライブラリへ追加しました`, "success");
  }, [mutateProject, notify, openVoiceLibrary]);

  const applyTrainedLoraModel = useCallback((trainedModel, requestedTarget = null) => {
    if (trainedModelMethod(trainedModel) !== "lora") {
      notify("LoRAモデルを選択してください", "error");
      return;
    }
    const assetPath = trainedModelAssetPath(trainedModel);
    const currentVoices = projectRef.current.voices || [];
    const existing = findVoiceUsingAsset(currentVoices, assetPath, "lora");
    if (existing) {
      setSelectedVoiceId(existing.id);
      openVoiceLibrary(existing.id);
      notify(`「${existing.name}」にこのLoRAを適用済みです`, "info");
      return;
    }
    if (!requestedTarget?.id) {
      notify("LoRAを適用するボイスを選択してください", "error");
      return;
    }
    const target = currentVoices.find((voice) => voice.id === requestedTarget.id);
    if (!target) {
      notify("LoRAを適用するボイスがありません", "error");
      return;
    }
    if (
      target.loraAdapter
      && normalizeAssetPath(target.loraAdapter) !== normalizeAssetPath(assetPath)
    ) {
      notify(`「${target.name}」には既に別のLoRAが設定されています。既存設定を確認してから適用してください`, "error");
      return;
    }
    let nextVoice;
    try {
      nextVoice = mapLoraModelToVoice(trainedModel, target);
    } catch (error) {
      notify(error.message, "error");
      return;
    }
    mutateProject((current) => ({
      ...current,
      voices: current.voices.map((voice) => voice.id === target.id ? nextVoice : voice),
    }));
    setTrainedModels((current) => current.some((item) => item.id === trainedModel?.id) ? current : [...current, trainedModel]);
    setSelectedVoiceId(target.id);
    openVoiceLibrary(target.id);
    notify(`「${target.name}」へLoRAを適用しました`, "success");
  }, [mutateProject, notify, openVoiceLibrary, selectedVoiceId]);

  const mutateLine = useCallback((lineId, patch, invalidate = true) => {
    if (invalidate || "actingDirection" in patch) {
      lineRevisionsRef.current.set(lineId, (lineRevisionsRef.current.get(lineId) || 0) + 1);
    }
    mutateProject((current) => ({
      ...current,
      lines: updateLine(current.lines, lineId, patch, invalidate),
    }));
  }, [mutateProject]);

  const focusLine = useCallback((lineId) => {
    setSelectedLineId(lineId);
    requestAnimationFrame(() => lineTextRefs.current.get(lineId)?.focus());
  }, []);

  const releaseAudioFiles = useCallback(async (audioFiles) => {
    if (!audioFiles.length) return;
    await projectSaveRef.current?.catch(() => {});
    const retained = new Set(audioFilesForProject(projectRef.current));
    const files = [...new Set(audioFiles)].filter((file) => file && !retained.has(file));
    if (!files.length) return;
    try {
      await api.releaseAudio(files);
    } catch (error) {
      notify(`不要になった音声を削除できませんでした: ${error.message}`, "error");
    }
  }, [notify]);

  const rememberTextSelection = useCallback((key, element) => {
    textSelectionRef.current.set(key, {
      start: element.selectionStart,
      end: element.selectionEnd,
    });
  }, []);

  const openEmojiPicker = useCallback((event, target) => {
    event.stopPropagation();
    const triggerRect = event.currentTarget.getBoundingClientRect();
    const width = Math.min(410, window.innerWidth - 20);
    const left = Math.max(10, Math.min(triggerRect.right - width, window.innerWidth - width - 10));
    const showBelow = window.innerHeight - triggerRect.bottom >= 390;
    const position = showBelow
      ? { top: triggerRect.bottom + 8, left, width }
      : { bottom: window.innerHeight - triggerRect.top + 8, left, width };
    setEmojiExpanded(false);
    setEmojiPicker({ target, position });
  }, []);

  const insertEmoji = useCallback((emoji) => {
    const target = emojiPicker?.target;
    if (!target) return;
    const key = target.kind === "line" ? `line:${target.id}` : "live";
    const element = target.kind === "line" ? lineTextRefs.current.get(target.id) : liveTextRef.current;
    const selection = textSelectionRef.current.get(key) || {
      start: element?.selectionStart,
      end: element?.selectionEnd,
    };
    const source = target.kind === "line"
      ? projectRef.current.lines.find((line) => line.id === target.id)?.text || ""
      : liveTextRef.current?.value || liveInput;
    const inserted = insertAtSelection(source, emoji, selection.start, selection.end);
    if (target.kind === "line") mutateLine(target.id, { text: inserted.text });
    else setLiveInput(inserted.text);
    textSelectionRef.current.set(key, { start: inserted.caret, end: inserted.caret });
    setEmojiPicker(null);
    window.requestAnimationFrame(() => {
      const current = target.kind === "line" ? lineTextRefs.current.get(target.id) : liveTextRef.current;
      current?.focus();
      current?.setSelectionRange(inserted.caret, inserted.caret);
    });
  }, [emojiPicker, liveInput, mutateLine]);

  const buildPayload = useCallback((line, voice) => {
    return buildSynthesisPayload({
      line,
      voice,
      synthesisText: synthTextForLine(line.text, line.readings),
      irodoriVersion: model.irodori_version,
      meanflow: model.is_meanflow === true,
    });
  }, [model.irodori_version, model.is_meanflow]);

  const openAnnotationEditor = useCallback(async (line) => {
    if (!line?.text?.trim()) {
      notify("先に読み上げ文章を入力してください", "error");
      return;
    }
    setAnnotationTarget({ ...line, source: line.source || "line" });
    setAnnotationBusy(true);
    setAnnotationDetected([]);
    setAnnotationChoices({});
    setActiveModal("annotations");
    try {
      const result = await api.detectAnnotations(line.text);
      const detected = normalizeDetectedAnnotations(result.annotations || []);
      setAnnotationDetected(detected);
      setAnnotationChoices(Object.fromEntries(
        detected.map((annotation, index) => [index, annotation.candidates?.[0]?.reading || ""]),
      ));
      if (!detected.length) notify("自動で候補を見つけられませんでした。", "info");
    } catch (error) {
      notify(`読み注釈を検出できませんでした: ${error.message}`, "error");
    } finally {
      setAnnotationBusy(false);
    }
  }, [notify]);

  const openLiveAnnotationEditor = useCallback(async () => {
    if (!liveInput.trim()) {
      notify("先に発話文章を入力してください", "error");
      return;
    }
    await openAnnotationEditor({ id: "live-draft", text: liveInput, readings: liveReadings, source: "live" });
  }, [liveInput, liveReadings, notify, openAnnotationEditor]);

  const applyAnnotation = useCallback((annotation, index) => {
    if (!annotationTarget) return;
    const reading = annotationChoices[index] || annotation.candidates?.[0]?.reading || "";
    const applied = appliedReadingFromAnnotation(annotation, reading);
    if (!applied) return;
    const sourceText = annotationTarget.text;
    const existingReadings = annotationTarget.readings || [];
    const readings = validateReadings(sourceText, [
      ...existingReadings.filter((entry) => (
        entry.start !== annotation.start || entry.end !== annotation.end
      )),
      applied,
    ]);
    if (annotationTarget.source === "live") {
      setLiveReadings(readings);
    } else {
      const current = projectRef.current.lines.find((line) => line.id === annotationTarget.id);
      if (!current) return;
      mutateLine(current.id, { readings }, true);
    }
    setAnnotationTarget((target) => target ? { ...target, readings } : target);
    notify(`「${annotation.surface}」の読みを適用しました`, "success");
  }, [annotationChoices, annotationTarget, mutateLine, notify]);

  const handleImportFile = useCallback(async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setImportFileBusy(true);
    try {
      const parsed = await parseDocumentImport(file);
      setImportText(toImportedText(parsed));
      setImportPreview(parsed);
      notify(`${parsed.format.toUpperCase()}を読み込みました。内容を確認して追加してください`, "success");
    } catch (error) {
      notify(error.message || "文書を読み込めませんでした", "error");
    } finally {
      setImportFileBusy(false);
    }
  }, [notify]);

  const submitSynthesis = useCallback(async (payload, tracking) => {
    setQueueCount((count) => count + 1);
    try {
      const queued = await api.synthesize(payload);
      tracking.onProgress?.(queued);
      return await waitForSynthesisJob(api, queued.id, tracking);
    } finally {
      setQueueCount((count) => Math.max(0, count - 1));
    }
  }, []);

  const generateLine = useCallback(async (lineId, paramsOverride = null) => {
    if (generationPromisesRef.current.has(lineId)) return generationPromisesRef.current.get(lineId);
    const session = projectSessionRef.current;
    const cancellation = { requested: false };
    generationCancelsRef.current.set(lineId, cancellation);
    const promise = (async () => {
      const currentProject = projectRef.current;
      const baseLine = currentProject.lines.find((item) => item.id === lineId);
      if (!baseLine?.text.trim()) throw new Error("読み上げ文章を入力してください");
      const voiceForLine = (project, line) => project.voices.find((voice) => voice.id === line.voiceId) || project.voices[0];
      const voice = voiceForLine(currentProject, baseLine);
      const line = paramsOverride
        ? { ...baseLine, params: { ...baseLine.params, ...paramsOverride } }
        : baseLine;
      const input = synthesisInputKey(baseLine, voice, model.irodori_version, model.is_meanflow === true);
      const stillInProject = () => projectSessionRef.current === session;
      const getLatestLine = () => stillInProject()
        && projectRef.current.lines.find((item) => item.id === lineId);
      mutateLine(lineId, { status: "queued", jobId: null, error: null }, false);
      try {
        const invalid = voice && voicePersistenceError(voice);
        if (invalid) throw new Error(invalid);
        const result = await submitSynthesis(buildPayload(line, voice), {
          shouldCancel: () => cancellation.requested || !getLatestLine(),
          onProgress: (job) => {
            const latest = getLatestLine();
            if (!latest) return;
            const status = job.status === "running" ? "running" : "queued";
            if (latest.jobId !== job.id || latest.status !== status) {
              mutateLine(lineId, { status, jobId: job.id }, false);
            }
          },
          onConnectionWait: (waiting) => {
            if (getLatestLine()) mutateLine(lineId, { error: waiting ? JOB_RECONNECT_MESSAGE : null }, false);
          },
        });
        const latestProject = projectRef.current;
        const latestLine = getLatestLine();
        const sameInput = latestLine
          && baseLine.voiceId === latestLine.voiceId
          && input === synthesisInputKey(latestLine, voiceForLine(latestProject, latestLine), model.irodori_version, model.is_meanflow === true);
        if (cancellation.requested || !sameInput) {
          void releaseAudioFiles([result.audio_file]);
          throw new DOMException(cancellation.requested ? "生成をキャンセルしました" : latestLine
            ? "生成中に入力またはボイス設定が変更されました。もう一度生成してください"
            : "生成対象の行を閉じました", "AbortError");
        }
        const projectedLine = appendLineTake([latestLine], lineId, {
          audioFile: result.audio_file,
          duration: result.duration,
          generationSeconds: result.generation_seconds,
          usedSeed: result.used_seed,
          jobId: result.id,
          stale: false,
        })[0];
        const projectedProject = {
          ...latestProject,
          lines: latestProject.lines.map((item) => (
            item.id === lineId ? projectedLine : item
          )),
        };
        const retainedAudio = new Set(audioFilesForProject(projectedProject));
        const discardedAudio = removedAudioFiles(latestLine, projectedLine)
          .filter((audioFile) => !retainedAudio.has(audioFile));
        mutateProject(projectedProject);
        void releaseAudioFiles(discardedAudio);
        return result;
      } catch (error) {
        if (getLatestLine()) {
          mutateLine(lineId, { ...synthesisErrorState(error), jobId: null }, false);
        }
        throw error;
      }
    })();
    generationPromisesRef.current.set(lineId, promise);
    try {
      return await promise;
    } finally {
      if (generationPromisesRef.current.get(lineId) === promise) generationPromisesRef.current.delete(lineId);
      if (generationCancelsRef.current.get(lineId) === cancellation) generationCancelsRef.current.delete(lineId);
    }
  }, [buildPayload, model.irodori_version, model.is_meanflow, mutateLine, mutateProject, releaseAudioFiles, submitSynthesis]);

  const generateLineCandidates = useCallback(async (lineId) => {
    const currentProject = projectRef.current;
    const session = projectSessionRef.current;
    const current = currentProject.lines.find((item) => item.id === lineId);
    if (!current) return;
    const remaining = Math.max(0, 4 - (current.takes || []).length);
    if (!remaining) {
      notify("この行はすでに4テイクあります", "info");
      return;
    }
    try {
      const voice = currentProject.voices.find((item) => item.id === current.voiceId) || currentProject.voices[0];
      const seed = buildPayload(current, voice).seed;
      const seeds = nextCandidateSeeds({ ...current, params: { seed } }, remaining);
      for (let index = 0; index < remaining; index += 1) {
        if (projectSessionRef.current !== session) return;
        await generateLine(lineId, { seed: seeds[index] });
      }
      notify(`${remaining}件の候補テイクを追加しました`, "success");
    } catch (error) {
      notify(error.message, "error");
    }
  }, [buildPayload, generateLine, notify]);

  const regenerateLine = useCallback(async (lineId) => {
    try {
      await generateLine(lineId);
      notify("現在の設定で新しいテイクを追加しました", "success");
    } catch (error) {
      notify(error.message, "error");
    }
  }, [generateLine, notify]);

  const stopPlayback = useCallback(() => {
    sequenceTokenRef.current += 1;
    sequenceLineRef.current = null;
    setSequenceActive(false);
    cancelPlaybackRef.current?.();
    const audio = audioRef.current;
    if (audio) {
      audio.pause();
      audio.currentTime = 0;
    }
    setSpeakingLineId(null);
  }, []);

  const primePlayback = useCallback(() => {
    if (playbackPrimedRef.current) return;
    const primer = new Audio(SILENT_PLAYBACK_PRIMER);
    const attempt = primer.play();
    if (!attempt) {
      playbackPrimedRef.current = true;
      return;
    }
    attempt.then(() => {
      playbackPrimedRef.current = true;
      primer.pause();
      primer.removeAttribute("src");
      primer.load();
    }).catch(() => {
      primer.removeAttribute("src");
      primer.load();
    });
  }, []);

  const changeLineVoice = useCallback((lineId, voiceId) => {
    const current = projectRef.current;
    const line = current.lines.find((item) => item.id === lineId);
    const voice = current.voices.find((item) => item.id === voiceId);
    if (!line || !voice || line.voiceId === voiceId) return;
    const library = presetLibraries[voice.apiProfileId];
    if (library?.loading) { notify("ボイスのプリセットを読み込んでいます"); return; }
    const preset = library?.presets.find((item) => item.id === library.defaultPresetId);
    const patch = preset ? applyCaptionPreset(preset) : { captionOverride: false, captionPresetId: null, captionPresetBaseline: null };
    for (const key of ["caption", "voiceCaption"]) {
      const baseline = line.captionPresetBaseline;
      const modified = baseline && key in baseline
        ? (line[key] ?? "") !== baseline[key]
        : Boolean(line[key] || (key === "caption" && line.captionOverride));
      if (modified) {
        patch[key] = line[key];
        if (key === "caption") patch.captionOverride = true;
      }
      else if (!(key in patch)) patch[key] = "";
    }
    if (speakingLineId === lineId) stopPlayback();
    setSelectedLineId(lineId);
    mutateLine(lineId, { ...patch, voiceId });
  }, [mutateLine, notify, presetLibraries, speakingLineId, stopPlayback]);

  const chooseLineTake = useCallback((lineId, takeId) => {
    if (speakingLineId === lineId) stopPlayback();
    const line = projectRef.current.lines.find((entry) => entry.id === lineId);
    setSelectedLineId(lineId);
    if (line?.voiceId) setSelectedVoiceId(line.voiceId);
    mutateProject((current) => ({
      ...current,
      lines: selectLineTake(current.lines, lineId, takeId),
    }));
  }, [mutateProject, speakingLineId, stopPlayback]);

  const playAudio = useCallback((audioFile, lineId) => new Promise((resolve, reject) => {
    const audio = audioRef.current;
    if (!audio) return reject(new Error("Audio player unavailable"));
    cancelPlaybackRef.current?.();
    setSpeakingLineId(lineId);
    let settled = false;
    const finish = (result, error) => {
      if (settled) return;
      settled = true;
      audio.removeEventListener("ended", ended);
      audio.removeEventListener("error", fail);
      cancelPlaybackRef.current = null;
      setSpeakingLineId(null);
      if (error) reject(error);
      else resolve(result);
    };
    const ended = () => finish(true);
    const fail = (error) => {
      const cause = typeof error?.name === "string" || typeof error?.message === "string"
        ? error
        : audio.error;
      finish(false, new Error(playbackFailureMessage(cause)));
    };
    audio.addEventListener("ended", ended, { once: true });
    audio.addEventListener("error", fail, { once: true });
    cancelPlaybackRef.current = () => finish(false);
    audio.src = audioUrl(audioFile);
    audio.load();
    const beginPlayback = async () => {
      try {
        await audio.play();
        if (!settled) playbackPrimedRef.current = true;
      } catch (error) {
        if (settled) return;
        if (shouldRetryWithSystemOutput(error, audio.sinkId)) {
          try {
            await applyAudioOutput("");
            if (settled) return;
            rememberAudioOutput({ deviceId: "", label: "システム既定" });
            setAudioOutputs(normalizeAudioOutputs());
            setAudioOutputStatus("locked-default");
            notify("選択中の出力先で再生できないため、システム既定で再試行します", "error");
            await audio.play();
            if (!settled) playbackPrimedRef.current = true;
            return;
          } catch (fallbackError) {
            fail(fallbackError);
            return;
          }
        }
        fail(error);
      }
    };
    beginPlayback();
  }), [applyAudioOutput, notify, rememberAudioOutput]);

  const playLine = useCallback(async (lineId) => {
    stopPlayback();
    const token = sequenceTokenRef.current;
    try {
      primePlayback();
      setSelectedLineId(lineId);
      let line = projectRef.current.lines.find((item) => item.id === lineId);
      if (!line?.audioFile || line.stale) {
        const result = await generateLine(lineId);
        line = { ...line, audioFile: result.audio_file, stale: false };
      }
      if (sequenceTokenRef.current === token) await playAudio(line.audioFile, lineId);
    } catch (error) {
      if (sequenceTokenRef.current === token) notify(error.message, "error");
    }
  }, [generateLine, notify, playAudio, primePlayback, stopPlayback]);

  const playFrom = useCallback(async (startLineId) => {
    stopPlayback();
    primePlayback();
    const token = sequenceTokenRef.current;
    setSequenceActive(true);
    const lines = projectRef.current.lines;
    const startIndex = Math.max(0, lines.findIndex((line) => line.id === startLineId));
    try {
      for (const { id } of lines.slice(startIndex)) {
        if (sequenceTokenRef.current !== token) break;
        let line = projectRef.current.lines.find((item) => item.id === id);
        if (!line?.text.trim()) continue;
        sequenceLineRef.current = id;
        if (!line.audioFile || line.stale) {
          const result = await generateLine(id);
          line = { ...line, audioFile: result.audio_file, stale: false };
        }
        if (sequenceTokenRef.current !== token) break;
        const completed = await playAudio(line.audioFile, id);
        if (!completed) break;
      }
    } catch (error) {
      if (sequenceTokenRef.current === token) notify(error.message, "error");
    } finally {
      if (sequenceTokenRef.current === token) {
        sequenceLineRef.current = null;
        setSequenceActive(false);
        setSpeakingLineId(null);
      }
    }
  }, [generateLine, notify, playAudio, primePlayback, stopPlayback]);

  const generateAllMissing = useCallback(async () => {
    const session = projectSessionRef.current;
    const targets = projectRef.current.lines.filter((line) => line.text.trim() && (!line.audioFile || line.stale));
    if (!targets.length) {
      notify("すべて生成済みです");
      return true;
    }
    for (let index = 0; index < targets.length; index += 1) {
      if (projectSessionRef.current !== session) return false;
      try {
        await generateLine(targets[index].id);
      } catch (error) {
        notify(`${index + 1}件目で停止しました: ${error.message}`, "error");
        return false;
      }
    }
    notify(`${targets.length}件の音声を生成しました`, "success");
    return true;
  }, [generateLine, notify]);

  const newLineDefaults = useCallback((afterId) => {
    const current = projectRef.current;
    const previous = current.lines.find((line) => line.id === afterId);
    const voice = current.voices.find((item) => item.id === (defaultVoiceId || previous?.voiceId)) || current.voices[0];
    const library = presetLibraries[voice?.apiProfileId];
    if (library?.loading) return null;
    const preset = library?.presets.find((item) => item.id === library.defaultPresetId);
    return { voiceId: voice?.id, ...(preset ? applyCaptionPreset(preset) : {}) };
  }, [defaultVoiceId, presetLibraries]);

  const addLine = useCallback((afterId = null) => {
    const defaults = newLineDefaults(afterId);
    if (!defaults) { notify("既定のプリセットを読み込んでいます"); return; }
    const newLine = createLine(defaults);
    mutateProject((current) => {
      const index = afterId ? current.lines.findIndex((line) => line.id === afterId) + 1 : current.lines.length;
      const lines = [...current.lines];
      lines.splice(Math.max(0, index), 0, newLine);
      return { ...current, lines };
    });
    focusLine(newLine.id);
  }, [focusLine, mutateProject, newLineDefaults, notify]);

  const duplicateDialogue = useCallback((lineId) => {
    const current = projectRef.current;
    const index = current.lines.findIndex((line) => line.id === lineId);
    if (index < 0) return;
    const lines = duplicateLine(current.lines, lineId);
    mutateProject({ ...current, lines });
    focusLine(lines[index + 1].id);
  }, [focusLine, mutateProject]);

  const removeLine = useCallback((lineId) => {
    const currentProject = projectRef.current;
    const removedLine = currentProject.lines.find((line) => line.id === lineId);
    if (!removedLine || currentProject.lines.length === 1) return;
    if (speakingLineId === lineId) stopPlayback();
    const remainingProject = {
      ...currentProject,
      lines: currentProject.lines.filter((line) => line.id !== lineId),
    };
    const retainedAudio = new Set(audioFilesForProject(remainingProject));
    const releasedAudio = audioFilesForLine(removedLine)
      .filter((audioFile) => !retainedAudio.has(audioFile));
    mutateProject((current) => {
      const index = current.lines.findIndex((line) => line.id === lineId);
      const lines = current.lines.filter((line) => line.id !== lineId);
      if (selectedLineId === lineId) focusLine(lines[Math.min(index, lines.length - 1)].id);
      return { ...current, lines };
    });
    directorRequestsRef.current.get(lineId)?.abort();
    externalEditsRef.current.delete(lineId);
    lineRevisionsRef.current.delete(lineId);
    releaseAudioFiles(releasedAudio);
  }, [focusLine, mutateProject, releaseAudioFiles, selectedLineId, speakingLineId, stopPlayback]);

  const handleLoadModel = useCallback(async () => {
    setModelLoading(true);
    try {
      const catalogEntriesForLoad = modelCatalog.length > 0
        ? modelCatalog
        : (bootstrap?.model_catalog || []);
      const selectedEntry = findCatalogEntry(catalogEntriesForLoad, modelSettings);
      if (selectedEntry && (selectedEntry.supported === false || selectedEntry.available === false || selectedEntry.status === "error")) {
        throw new Error(selectedEntry.compatibility_message || selectedEntry.error || "このモデルは現在の環境では利用できません");
      }
      const checkpointInput = modelSettings.checkpoint?.trim() || "";
      const localCandidate = modelSettings.localPath?.trim() || checkpointInput;
      const isLocal = localCandidate.endsWith(".pt")
        || localCandidate.endsWith(".safetensors")
        || localCandidate.endsWith(".gguf")
        || Boolean(selectedEntry?.installed && modelSettings.localPath);
      const checkpoint = isLocal ? localCandidate : checkpointInput;
      const engine = engineForCatalogEntry(selectedEntry || {}, modelSettings.engine || IRODORI_ENGINE);
      const loaded = await api.loadModel({
        engine,
        checkpoint,
        model_device: modelSettings.modelDevice,
        model_precision: modelSettings.modelPrecision,
        codec_device: modelSettings.codecDevice,
        codec_precision: modelSettings.codecPrecision,
        compile_model: false,
        compile_dynamic: false,
        ...(engine === DRAMA3_ENGINE && drama3RuntimePath.trim()
          ? { drama3_runtime_path: drama3RuntimePath.trim() }
          : {}),
      });
      await api.updateStudioConfig({
        model_engine: engine,
        model_source: isLocal ? "local" : "huggingface",
        model_repo_id: isLocal ? undefined : checkpoint,
        model_checkpoint_path: isLocal ? checkpoint : undefined,
        drama3_runtime_path: drama3RuntimePath.trim() || undefined,
      });
      setModelSettings((current) => ({ ...current, engine }));
      setModel(loaded);
      setConnection("online");
      notify(`${loaded.name || "モデル"}をロードしました`, "success");
      setActiveModal(null);
      api.diagnostics().then(setDiagnostics).catch(() => {});
    } catch (error) {
      notify(error.message, "error");
    } finally {
      setModelLoading(false);
    }
  }, [bootstrap, drama3RuntimePath, modelCatalog, modelSettings, notify]);

  const selectCatalogModel = useCallback((entry) => {
    if (!entry || entry.supported === false || entry.available === false || entry.status === "error") return;
    const source = entry.source || entry.model || entry.id;
    setModelSettings((current) => ({
      ...current,
      engine: engineForCatalogEntry(entry, current.engine || IRODORI_ENGINE),
      checkpoint: source,
      localPath: entry.installed || entry.status === "installed" ? (entry.path || "") : "",
      modelPrecision: entry.quantization ? "bf16" : current.modelPrecision,
    }));
  }, []);

  const refreshModelCatalog = useCallback(async () => {
    try {
      const catalog = await api.listModels();
      setModelCatalog(catalog);
      return catalog;
    } catch (error) {
      notify(error.message, "error");
      return null;
    }
  }, [notify]);

  const refreshDiagnostics = useCallback(async () => {
    try {
      const payload = await api.diagnostics();
      setDiagnostics(payload);
      return payload;
    } catch (error) {
      notify(error.message, "error");
      return null;
    }
  }, [notify]);

  const openSettingsModal = useCallback(async () => {
    setActiveModal("settings");
    const data = await api.bootstrap().catch(() => null);
    if (data) setBootstrap(data);
    await api.readerAuthStatus().then((status) => setBootstrap((current) => ({ ...(current || {}), reader_api: status }))).catch(() => {});
    await refreshDiagnostics();
  }, [refreshDiagnostics]);

  const rotateReaderToken = useCallback(async () => {
    setReaderAuthBusy(true);
    try {
      const result = await api.rotateReaderToken(readerToken || readerCurrentToken || null);
      setReaderToken(result.token || null);
      setReaderCurrentToken("");
      setBootstrap((current) => ({ ...(current || {}), reader_api: result.status }));
      notify("Readerトークンを生成しました。表示中の値を拡張機能へ一度だけコピーしてください。", "success");
    } catch (error) {
      notify(error.message, "error");
    } finally {
      setReaderAuthBusy(false);
    }
  }, [notify, readerCurrentToken, readerToken]);

  const handleBackendInstall = useCallback(async () => {
    setBackendBusy(true);
    try {
      const result = await api.installBackend({ torch_backend: bootstrap?.backend?.torch_backend || "cu128" });
      notify(result.message || "バックエンドをインストールしました。Studio を再起動してください。", "success");
      const data = await api.bootstrap();
      setBootstrap(data);
      await refreshDiagnostics();
    } catch (error) {
      notify(error.message, "error");
    } finally {
      setBackendBusy(false);
    }
  }, [bootstrap?.backend?.torch_backend, notify, refreshDiagnostics]);

  const handleBackendRepair = useCallback(async () => {
    setBackendBusy(true);
    try {
      const result = await api.repairBackend();
      notify(
        result?.message || "バックエンドを修復しました。Studio を再起動してください。",
        result?.deferred ? "info" : "success",
      );
      const data = await api.bootstrap();
      setBootstrap(data);
      await refreshDiagnostics();
    } catch (error) {
      notify(error.message, "error");
    } finally {
      setBackendBusy(false);
    }
  }, [notify, refreshDiagnostics]);

  const handleBackendUpdate = useCallback(async () => {
    setBackendBusy(true);
    try {
      await api.checkBackendUpdates();
      const result = await api.updateBackend({});
      notify(
        result?.message || "バックエンドを更新しました。Studio を再起動してください。",
        result?.deferred ? "info" : "success",
      );
      const data = await api.bootstrap();
      setBootstrap(data);
      await refreshDiagnostics();
    } catch (error) {
      notify(error.message, "error");
    } finally {
      setBackendBusy(false);
    }
  }, [notify, refreshDiagnostics]);

  const updateBackendMode = useCallback(async (mode) => {
    try {
      await api.updateStudioConfig({ backend_mode: mode });
      const data = await api.bootstrap();
      setBootstrap(data);
      await refreshDiagnostics();
    } catch (error) {
      notify(error.message, "error");
    }
  }, [notify, refreshDiagnostics]);

  const validateExternalBackendPath = useCallback(async (path) => {
    try {
      const result = await api.validateExternalBackendPath(path);
      notify(
        result.valid ? "External backend パスは有効です。" : "Irodori-TTS として認識できません。",
        result.valid ? "success" : "error",
      );
    } catch (error) {
      notify(error.message, "error");
    }
  }, [notify]);

  const applyExternalBackendPath = useCallback(async (path) => {
    try {
      const trimmed = path.trim();
      const result = await api.applyExternalBackendPath(trimmed);
      notify(result.message || "External backend パスを保存しました。Studio を再起動してください。", "success");
      const data = await api.bootstrap();
      setBootstrap(data);
      await refreshDiagnostics();
    } catch (error) {
      notify(error.message, "error");
    }
  }, [notify, refreshDiagnostics]);

  const updateTorchBackend = useCallback(async (torchBackend) => {
    const supported = bootstrap?.backend?.supported_torch_backends || ["cpu", "cu128"];
    if (!supported.includes(torchBackend)) {
      notify(`この環境では ${torchBackend} は利用できません。`, "error");
      return;
    }
    try {
      await api.updateStudioConfig({ torch_backend: torchBackend });
      const data = await api.bootstrap();
      setBootstrap(data);
    } catch (error) {
      notify(error.message, "error");
    }
  }, [bootstrap?.backend?.supported_torch_backends, notify]);

  const updateHuggingFaceHome = useCallback(async (path) => {
    try {
      const value = String(path || "").trim();
      await api.updateStudioConfig({ hugging_face_home_path: value });
      const data = await api.bootstrap();
      setBootstrap(data);
      setModelCatalog(data.model_catalog || []);
      notify(
        value
          ? "Hugging Face cache場所を保存しました。Studioを再起動すると適用されます。"
          : "Hugging Face cache場所を既定値へ戻しました。Studioを再起動すると適用されます。",
        "success",
      );
    } catch (error) {
      notify(error.message, "error");
    }
  }, [notify]);

  const updateDrama3RuntimePath = useCallback(async (path) => {
    const value = String(path || "").trim();
    try {
      await api.updateStudioConfig({ drama3_runtime_path: value });
      setDrama3RuntimePath(value);
      setBootstrap((current) => current ? {
        ...current,
        studio_config: {
          ...(current.studio_config || {}),
          drama3RuntimePath: value,
          drama3_runtime_path: value,
        },
      } : current);
      notify(value ? "Drama3 runtimeの場所を保存しました。" : "Drama3 runtimeの場所を既定値へ戻しました。", "success");
    } catch (error) {
      notify(error.message, "error");
    }
  }, [notify]);

  const choosePath = useCallback(async (kind, multiple, onPaths) => {
    try {
      const result = await api.dialog(kind, multiple);
      if (result.paths.length) onPaths(result.paths);
    } catch (error) {
      notify(error.message, "error");
    }
  }, [notify]);

  const updateActiveProjectName = useCallback((name) => {
    activeProjectNameRef.current = name;
    setActiveProjectName(name);
  }, []);

  const activateProject = useCallback((rawProject, storageName = null) => {
    const loaded = mergeVoiceLibrary(hydrateProject(rawProject), serverVoiceProfiles);
    stopPlayback();
    projectSessionRef.current += 1;
    generationPromisesRef.current.clear();
    generationCancelsRef.current.clear();
    for (const request of directorRequestsRef.current.values()) request.abort();
    directorRequestsRef.current.clear();
    setDirectorJobs({});
    externalEditsRef.current.clear();
    lineRevisionsRef.current.clear();
    projectRef.current = loaded;
    setProject(loaded);
    setSavedProject(loaded);
    setSelectedLineId(loaded.lines[0]?.id || null);
    setSelectedVoiceId(loaded.voices[0]?.id || null);
    setLiveVoiceId(loaded.voices[0]?.id || null);
    updateActiveProjectName(storageName);
  }, [serverVoiceProfiles, stopPlayback, updateActiveProjectName]);

  const persistCurrentProject = useCallback(async () => {
    if (projectSaveRef.current) return projectSaveRef.current;
    setProjectSaving(true);
    const session = projectSessionRef.current;
    const save = (async () => {
      let result;
      let snapshot;
      do {
        snapshot = projectRef.current;
        const title = String(snapshot.title || "").trim();
        if (!title) throw new Error("プロジェクト名を入力してください");
        result = await api.saveProject(activeProjectNameRef.current || title, {
          ...snapshot,
          title,
          updatedAt: new Date().toISOString(),
        });
        if (projectSessionRef.current !== session) break;
        updateActiveProjectName(result.name);
        setSavedProject(snapshot);
      } while (projectRef.current !== snapshot);
      return result;
    })();
    projectSaveRef.current = save;
    try {
      return await save;
    } finally {
      projectSaveRef.current = null;
      setProjectSaving(false);
    }
  }, [updateActiveProjectName]);

  const saveProject = useCallback(async () => {
    if (projectBusy) return;
    try {
      await persistCurrentProject();
      notify("プロジェクトを保存しました", "success");
    } catch (error) {
      notify(error.message, "error");
    }
  }, [notify, persistCurrentProject, projectBusy]);

  const refreshProjects = useCallback(async () => {
    const projects = await api.projects();
    setSavedProjects(projects);
    return projects;
  }, []);

  const openProjectsModal = useCallback(async () => {
    setActiveModal("projects");
    setProjectBusy(true);
    try {
      const projects = await refreshProjects();
      setNewProjectName(nextAvailableProjectName(projects, projectRef.current.title));
    } catch (error) {
      setSavedProjects([]);
      setNewProjectName(nextAvailableProjectName([], projectRef.current.title));
      notify(error.message, "error");
    } finally {
      setProjectBusy(false);
    }
  }, [notify, refreshProjects]);

  const createProject = useCallback(async () => {
    const name = newProjectName.trim();
    if (!name) {
      notify("新しいプロジェクトの名前を入力してください", "error");
      return;
    }
    setProjectBusy(true);
    try {
      await persistCurrentProject();
      const previous = projectRef.current;
      const fresh = { ...createDefaultProject(), title: name, updatedAt: new Date().toISOString() };
      const result = await api.createProject(name, fresh);
      if (projectRef.current !== previous) await persistCurrentProject();
      activateProject(fresh, result.name);
      setActiveModal(null);
      notify(`「${name}」を作成しました`, "success");
    } catch (error) {
      notify(error.message, "error");
      try {
        const projects = await refreshProjects();
        setNewProjectName(nextAvailableProjectName(projects, projectRef.current.title));
      } catch {
        // Keep the entered name when the project list is temporarily unavailable.
      }
    } finally {
      setProjectBusy(false);
    }
  }, [activateProject, newProjectName, notify, persistCurrentProject, refreshProjects]);

  const loadSavedProject = useCallback(async (saved) => {
    if (saved.storage_name === activeProjectName) {
      setActiveModal(null);
      return;
    }
    setProjectBusy(true);
    try {
      const loaded = await api.loadProject(saved.storage_name);
      await persistCurrentProject();
      activateProject(loaded, saved.storage_name);
      setActiveModal(null);
      notify(`「${saved.name}」を開きました`, "success");
    } catch (error) {
      notify(error.message, "error");
    } finally {
      setProjectBusy(false);
    }
  }, [activateProject, activeProjectName, notify, persistCurrentProject]);

  const deleteSavedProject = useCallback(async (saved) => {
    setProjectBusy(true);
    try {
      await projectSaveRef.current;
      await api.deleteProject(saved.storage_name);
      if (saved.storage_name === activeProjectName) {
        const activeAudioFiles = audioFilesForProject(projectRef.current);
        activateProject(createDefaultProject(), null);
        await releaseAudioFiles(activeAudioFiles);
      }
      const remaining = await refreshProjects();
      setNewProjectName(nextAvailableProjectName(remaining, projectRef.current.title));
      setProjectDeleteTarget(null);
      notify(`「${saved.name}」を削除しました`, "success");
    } catch (error) {
      notify(error.message, "error");
    } finally {
      setProjectBusy(false);
    }
  }, [activateProject, activeProjectName, notify, refreshProjects, releaseAudioFiles]);

  const openProjectRename = useCallback((saved = null) => {
    const target = saved || {
      name: projectRef.current.title,
      storage_name: activeProjectName,
    };
    setProjectRenameTarget(target);
    setProjectRenameName(target.name || "");
  }, [activeProjectName]);

  const renameProject = useCallback(async () => {
    const name = projectRenameName.trim();
    if (!projectRenameTarget || !name || projectBusy) return;
    setProjectBusy(true);
    try {
      const isCurrent = projectRenameTarget.storage_name === activeProjectName
        || (!projectRenameTarget.storage_name && !activeProjectName);
      if (isCurrent && activeProjectName) await persistCurrentProject();
      if (projectRenameTarget.storage_name) {
        const result = await api.renameProject(projectRenameTarget.storage_name, name);
        if (isCurrent) {
          mutateProject({ title: name });
          updateActiveProjectName(result.name);
          await persistCurrentProject();
        }
      } else {
        const previous = projectRef.current;
        const next = { ...previous, title: name, updatedAt: new Date().toISOString() };
        const result = await api.saveProject(name, next);
        const changed = projectRef.current !== previous;
        mutateProject({ title: name });
        updateActiveProjectName(result.name);
        if (changed) await persistCurrentProject();
      }
      await refreshProjects();
      setProjectRenameTarget(null);
      notify(`プロジェクト名を「${name}」へ変更しました`, "success");
    } catch (error) {
      notify(error.message, "error");
    } finally {
      setProjectBusy(false);
    }
  }, [activeProjectName, mutateProject, notify, persistCurrentProject, projectBusy, projectRenameName, projectRenameTarget, refreshProjects, updateActiveProjectName]);

  const exportProduction = useCallback(async () => {
    if (!productionLines.length) return;
    if (staleOrMissing.length) {
      notify("未生成または変更済みの行を先に生成してください", "error");
      return;
    }
    setExportBusy(true);
    try {
      const { blob, filename } = await api.exportProject({
        project_name: project.title,
        segments: productionLines.map((line) => {
          const voice = project.voices.find((item) => item.id === line.voiceId);
          return {
            id: line.id,
            text: line.text,
            caption: line.caption,
            voice_name: voice?.name || "",
            audio_file: line.audioFile,
            seed: line.usedSeed,
          };
        }),
        project,
        gap_ms: project.exportSettings.gapMs,
        include_master: project.exportSettings.includeMaster,
        include_srt: project.exportSettings.includeSrt,
        include_vtt: project.exportSettings.includeVtt,
        include_csv: project.exportSettings.includeCsv,
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      notify("制作パッケージを書き出しました", "success");
      setActiveModal(null);
    } catch (error) {
      notify(error.message, "error");
    } finally {
      setExportBusy(false);
    }
  }, [notify, productionLines, project, staleOrMissing.length]);

  const queueLiveItem = useCallback((input) => {
    primePlayback();
    const item = {
      id: uid("live"),
      text: input.text,
      readings: input.readings,
      caption: input.caption,
      voiceId: input.voiceId,
      profileId: input.profileId,
      preset: input.preset,
      status: "queued",
      audioFile: null,
      audioFiles: [],
      duration: null,
      segmentsReady: 0,
      segmentsTotal: 1,
      error: null,
    };
    setLiveItems((current) => [item, ...current]);
    liveQueueRef.current.push(item);

    if (!livePumpingRef.current) {
      livePumpingRef.current = true;
      (async () => {
        while (liveQueueRef.current.length) {
          const next = liveQueueRef.current.shift();
          const voice = projectRef.current.voices.find((entry) => next.profileId
            ? entry.apiProfileId === next.profileId
            : entry.id === next.voiceId);
          const generationToken = liveGenerationTokenRef.current;
          const playbackToken = sequenceTokenRef.current;
          const stopped = () => liveGenerationTokenRef.current !== generationToken;
          const generatedAudioFiles = [];
          try {
            if (!voice) throw new Error("使用したボイスが見つかりません。ボイスを選んで入力し直してください");
            const invalid = voicePersistenceError(voice);
            if (invalid) throw new Error(invalid);
            const engine = engineForVoice(voice);
            const segments = await planLiveSegments({
              text: next.text,
              readings: next.readings,
              engine,
              planSynthesis: api.synthesisPlan,
            });
            if (stopped()) continue;
            if (!segments.length) throw new Error("読み上げ文章を入力してください");
            setLiveItems((current) => current.map((entry) => entry.id === next.id ? {
              ...entry,
              status: "running",
              segmentsTotal: segments.length,
            } : entry));

            let seed = voiceSeedForEngine(voice, engine);
            let totalDuration = 0;
            let playbackError = null;
            let autoplay = true;

            const startSegment = async (index) => {
              const line = createLine({
                id: `${next.id}-${index + 1}`,
                text: segments.length === 1 ? next.text : segments[index],
                caption: next.caption,
                voiceId: next.voiceId,
                params: {
                  ...DEFAULT_PARAMS,
                  speed: voice.apiSpeed,
                  cfgScaleText: voice.apiCfgScaleText,
                  cfgScaleCaption: voice.apiCfgScaleCaption,
                  cfgScaleSpeaker: voice.apiCfgScaleSpeaker,
                  quality: next.preset,
                  numSteps: (model.is_meanflow ? meanflowQualityPresets : QUALITY_PRESETS)[next.preset].numSteps,
                  seed,
                },
              });
              if (seed != null) seed = seed === Number.MAX_SAFE_INTEGER ? 0 : seed + 1;
              const payload = { ...buildPayload(line, voice), synthesis_text: segments[index] };
              return submitSynthesis(payload, {
                shouldCancel: stopped,
                onConnectionWait: (waiting) => {
                  if (stopped()) return;
                  setLiveItems((current) => current.map((entry) => entry.id === next.id
                    ? { ...entry, error: waiting ? JOB_RECONNECT_MESSAGE : null }
                    : entry));
                },
              });
            };

            await runLiveSegmentPipeline({
              segmentCount: segments.length,
              produce: async (index) => {
                if (stopped()) throw new DOMException("生成をキャンセルしました", "AbortError");
                const result = await startSegment(index);
                generatedAudioFiles.push(result.audio_file);
                if (stopped()) throw new DOMException("生成をキャンセルしました", "AbortError");
                totalDuration += Number(result.duration || 0);
                setLiveItems((current) => current.map((entry) => entry.id === next.id ? {
                  ...entry,
                  status: "running",
                  audioFile: generatedAudioFiles[0],
                  audioFiles: [...generatedAudioFiles],
                  duration: totalDuration,
                  segmentsReady: index + 1,
                } : entry));
                return result;
              },
              consume: async (result) => {
                if (autoplay && !stopped() && sequenceTokenRef.current === playbackToken) {
                  try {
                    const completed = await playAudio(result.audio_file, next.id);
                    if (!completed) autoplay = false;
                  } catch (playError) {
                    playbackError = playError.message;
                    autoplay = false;
                  }
                }
              },
            });

            if (stopped()) throw new DOMException("生成をキャンセルしました", "AbortError");
            setLiveItems((current) => current.map((entry) => entry.id === next.id ? {
              ...entry,
              status: "ready",
              audioFile: generatedAudioFiles[0],
              audioFiles: [...generatedAudioFiles],
              duration: totalDuration,
              segmentsReady: segments.length,
              error: playbackError,
            } : entry));
            if (playbackError) notify(`${playbackError} 発話履歴から再生できます。`, "error");
          } catch (error) {
            await releaseAudioFiles(generatedAudioFiles);
            const cancelled = stopped() || error.name === "AbortError";
            setLiveItems((current) => current.map((entry) => entry.id === next.id ? {
              ...entry,
              status: cancelled ? "cancelled" : "failed",
              audioFile: null,
              audioFiles: [],
              duration: null,
              segmentsReady: 0,
              error: cancelled ? null : error.message,
            } : entry));
            if (!cancelled) notify(error.message, "error");
          }
        }
        livePumpingRef.current = false;
      })();
    }
  }, [buildPayload, notify, playAudio, primePlayback, releaseAudioFiles, submitSynthesis]);

  const enqueueLive = useCallback((rawText) => {
    const text = rawText.trim();
    if (!text) return;
    const start = Array.from(rawText.slice(0, rawText.length - rawText.trimStart().length)).length;
    const end = start + Array.from(text).length;
    queueLiveItem({
      text,
      readings: readingsForRange(rawText, liveReadings, start, end),
      caption: liveCaption,
      voiceId: liveVoiceId,
      profileId: projectRef.current.voices.find((voice) => voice.id === liveVoiceId)?.apiProfileId,
      preset: livePreset,
    });
    setLiveInput("");
    setLiveReadings([]);
  }, [liveCaption, livePreset, liveReadings, liveVoiceId, queueLiveItem]);

  const replayLiveItem = useCallback(async (item) => {
    stopPlayback();
    const token = sequenceTokenRef.current;
    primePlayback();
    const audioFiles = item.audioFiles?.length ? item.audioFiles : [item.audioFile].filter(Boolean);
    try {
      for (const audioFile of audioFiles) {
        if (sequenceTokenRef.current !== token) break;
        const completed = await playAudio(audioFile, item.id);
        if (!completed) break;
      }
    } catch (error) {
      notify(error.message, "error");
    }
  }, [notify, playAudio, primePlayback, stopPlayback]);

  const stopLive = useCallback(() => {
    liveGenerationTokenRef.current += 1;
    liveQueueRef.current = [];
    stopPlayback();
    setLiveItems((current) => current.map((item) => {
      if (item.status === "queued") return { ...item, status: "cancelled" };
      if (item.status === "running") return { ...item, error: "生成の停止を確認しています" };
      return item;
    }));
  }, [stopPlayback]);

  const applyExternalText = (line, text, readings = remapTaggedReadings(line.text, text, line.readings), insertions = null) => {
    if (readings.length < validateReadings(line.text, line.readings).length) {
      notify("読み注釈に重なる演技タグを適用できません。読み注釈の範囲を避けてください", "error");
      return false;
    }
    const edits = externalEditsRef.current.get(line.id) || { undo: [], redo: [] };
    edits.undo.push({ before: line.text, after: text, insertions });
    edits.redo = [];
    externalEditsRef.current.set(line.id, edits);
    mutateLine(line.id, { text, readings });
    return true;
  };

  const stepExternalEdit = (line, direction) => {
    const history = externalEditsRef.current.get(line.id);
    const edit = history?.[direction].at(-1);
    const from = direction === "undo" ? "after" : "before";
    const to = direction === "undo" ? "before" : "after";
    if (!edit || line.text !== edit[from]) return false;
    const readings = edit.insertions ? remapInsertedReadings(line.text, edit[to], line.readings, edit.insertions, direction === "undo") : remapTaggedReadings(line.text, edit[to], line.readings);
    if (readings.length < validateReadings(line.text, line.readings).length) {
      notify("読み注釈を保持できないため、演技タグの編集を取り消せません", "error");
      return true;
    }
    history[direction].pop();
    history[direction === "undo" ? "redo" : "undo"].push(edit);
    mutateLine(line.id, { text: edit[to], readings });
    const textarea = lineTextRefs.current.get(line.id);
    textarea?.setSelectionRange(edit[to].length, edit[to].length);
    return true;
  };

  const canTagLine = (line, voice = project.voices.find((item) => item.id === line?.voiceId)) => (
    Boolean(directorAnnotationFormat(model)) && !modelLoading && !isDrama3Voice(voice) && Boolean(line?.text.trim() && director.providerId && director.model && !director.loading && director.models.includes(director.model))
  );

  const annotateLine = async (id) => {
    const currentProject = projectRef.current;
    const index = currentProject.lines.findIndex((line) => line.id === id);
    const target = currentProject.lines[index];
    const voice = currentProject.voices.find((item) => item.id === target?.voiceId);
    if (directorRequestsRef.current.has(id)) return;
    if (!canTagLine(target, voice)) {
      notify("演技付与には、対応するIrodori v4/v5モデルとタグ付与エンジンのモデルを選択してください", "error");
      return;
    }
    const preset = presetLibraries[voice?.apiProfileId]?.presets.find((item) => item.id === target.captionPresetId);
    const request = new AbortController();
    const revision = lineRevisionsRef.current.get(id);
    const session = projectSessionRef.current;
    const annotationFormat = directorAnnotationFormat(model);
    const checkpoint = model.checkpoint;
    directorRequestsRef.current.set(id, request);
    setDirectorJobs((jobs) => ({ ...jobs, [id]: true }));
    try {
      const result = await directorApi.annotate({
        provider_id: director.providerId,
        model: director.model,
        annotation_format: annotationFormat,
        protected_spans: annotationFormat === "v4_emoji" ? validateReadings(target.text, target.readings).map(({ start, end }) => [start, end]) : [],
        text: target.text,
        direction: String(target.actingDirection || "").slice(0, 1000),
        context: {
          before: currentProject.lines[index - 1]?.text.slice(-800) || "",
          after: currentProject.lines[index + 1]?.text.slice(0, 800) || "",
          character: [voice?.name, voice?.defaultCaption].filter(Boolean).join("。").slice(0, 800),
          preset: (preset?.name || "").slice(0, 200),
          style_caption: (target.caption || voice?.defaultCaption || "").slice(0, 2000),
        },
      }, request.signal);
      if (request.signal.aborted || projectSessionRef.current !== session) return;
      if (directorAnnotationFormat(directorModelRef.current) !== annotationFormat || directorModelRef.current.checkpoint !== checkpoint) {
        notify("TTSモデルが変更されたため、AIの結果を適用しませんでした");
        return;
      }
      const latest = projectRef.current.lines.find((line) => line.id === id);
      if (!latest || lineRevisionsRef.current.get(id) !== revision || latest.text !== target.text) {
        notify("台詞が変更されたため、AIの結果を適用しませんでした");
        return;
      }
      if (result.text !== target.text) {
        const insertions = annotationFormat === "v4_emoji" ? result.insertions : null;
        const readings = insertions ? remapInsertedReadings(latest.text, result.text, latest.readings, insertions) : remapTaggedReadings(latest.text, result.text, latest.readings);
        if (applyExternalText(latest, result.text, readings, insertions)) notify(annotationFormat === "v4_emoji" ? "演技記号を適用しました" : "演技タグを適用しました", "success");
      } else notify("演技タグの変更はありません");
      if (result.embedding_warning) notify("意味検索を一部または全部利用できませんでした: " + result.embedding_warning);
    } catch (error) {
      if (!request.signal.aborted && projectSessionRef.current === session) notify(error.message, "error");
    } finally {
      if (directorRequestsRef.current.get(id) === request) {
        directorRequestsRef.current.delete(id);
        setDirectorJobs((jobs) => Object.fromEntries(Object.entries(jobs).filter(([lineId]) => lineId !== id)));
      }
    }
  };

  const insertCatalogTag = (tag) => {
    const line = projectRef.current.lines.find((item) => item.id === selectedLine?.id);
    if (!line) return;
    const selection = textSelectionRef.current.get('line:' + line.id);
    const end = Math.min(selection?.end ?? line.text.length, line.text.length);
    const start = Math.min(selection?.start ?? end, end);
    const scope = tag.match(/^<([a-z]+)><\/\1>$/);
    const inserted = scope ? wrapTag(line.text, start, end, scope[1]) : insertAtSelection(line.text, tag, start, start);
    if (!applyExternalText(line, inserted.text)) return;
    setView("script");
    focusLine(line.id);
    requestAnimationFrame(() => lineTextRefs.current.get(line.id)?.setSelectionRange(inserted.caret, inserted.caret));
  };

  const moveDialogue = (line, step, append = false) => {
    const lines = projectRef.current.lines;
    const next = lines[lines.findIndex((item) => item.id === line?.id) + step];
    if (next) focusLine(next.id);
    else if (append) addLine(line?.id);
  };

  const reorderDialogue = (line, step) => {
    const lines = [...projectRef.current.lines];
    const index = lines.findIndex((item) => item.id === line?.id);
    if (index < 0 || index + step < 0 || index + step >= lines.length) return;
    lines.splice(index, 1);
    lines.splice(index + step, 0, line);
    mutateProject((current) => ({ ...current, lines }));
    focusLine(line.id);
  };

  const closeProductionAudio = () => { if (productionAudioRef.current) productionAudioRef.current.open = false; };
  const executeProductionCommand = (id, line = selectedLine) => {
    if (id === "save") { void saveProject(); return true; }
    if (id === "palette") { setActiveModal("commands"); return true; }
    if (id === "cancel") {
      if (emojiPicker) { setEmojiPicker(null); return true; }
      if (productionAudioRef.current?.open) { closeProductionAudio(); return true; }
      const cancel = generationCancelsRef.current.get(sequenceLineRef.current || line?.id);
      if (cancel) cancel.requested = true;
      directorRequestsRef.current.get(line?.id)?.abort();
      stopPlayback();
      return true;
    }
    if (!line) return false;
    if (id === "undo" || id === "redo") return stepExternalEdit(line, id);
    if (id === "advance" || id === "next" || id === "previous") moveDialogue(line, id === "previous" ? -1 : 1, id === "advance");
    else if (id === "duplicate") duplicateDialogue(line.id);
    else if (id === "annotate") void annotateLine(line.id);
    else if (id === "play" && line.text.trim()) void playLine(line.id);
    else if (id === "sequence") void playFrom(line.id);
    return true;
  };

  useEffect(() => {
    const keydown = (event) => {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || activeModal || projectRenameTarget || projectDeleteTarget
        || document.querySelector("[aria-modal='true']") || document.body.classList.contains("studio-sorting")) return;
      if (view !== "script") {
        if (event.key === "Escape" && (emojiPicker || view === "live")) {
          if (emojiPicker) setEmojiPicker(null);
          else stopLive();
        }
        return;
      }
      const entry = event.target.closest?.("[data-dialogue-id]");
      const inDialogue = Boolean(entry && event.target.matches("textarea"));
      const line = projectRef.current.lines.find((item) => item.id === entry?.dataset.dialogueId) || selectedLine;
      const command = productionCommandForKey(event, inDialogue);
      if (command && executeProductionCommand(command, line)) event.preventDefault();
    };
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  });

  const speakingLine = project.lines.find((line) => line.id === speakingLineId) || liveItems.find((line) => line.id === speakingLineId);
  const importDefaults = newLineDefaults(selectedLine?.id);
  const command = (id, label, keys, run, disabled = false) => ({ id, label, keys, run, disabled });
  const isFirstLine = selectedLine === project.lines[0];
  const isLastLine = selectedLine === project.lines.at(-1);
  const commands = [
    command("advance", "次の台詞へ移動・追加", "Enter", () => selectedLine ? moveDialogue(selectedLine, 1, true) : addLine()),
    command("previous", "前の台詞へ移動", "Alt+↑", () => moveDialogue(selectedLine, -1), !selectedLine || isFirstLine),
    command("next", "次の台詞へ移動", "Alt+↓", () => moveDialogue(selectedLine, 1), !selectedLine || isLastLine),
    command("play", "台詞を生成して再生", "Ctrl+Enter", () => playLine(selectedLine.id), !selectedLine?.text.trim()),
    command("annotate", "AIで演技タグを付与", "Alt+Enter", () => annotateLine(selectedLine.id), !canTagLine(selectedLine)),
    command("sequence", "ここから連続再生", "Ctrl+Shift+Enter", () => playFrom(selectedLine.id), !selectedLine),
    command("duplicate", "台詞を複製", "Ctrl+D", () => duplicateDialogue(selectedLine.id), !selectedLine),
    command("save", "プロジェクトを保存", "Ctrl+S", saveProject, projectBusy),
    command("export", "制作ファイルを書き出す", "", () => setActiveModal("export")),
    command("projects", "プロジェクトを開く・管理", "", openProjectsModal),
    command("rename", "プロジェクト名を変更", "", () => openProjectRename()),
    command("add", "台詞を追加", "", () => addLine(selectedLine?.id)),
    command("import", "文章・文書をまとめて追加", "", () => setActiveModal("import")),
    command("up", "台詞を上に並べ替え", "", () => reorderDialogue(selectedLine, -1), !selectedLine || isFirstLine),
    command("down", "台詞を下に並べ替え", "", () => reorderDialogue(selectedLine, 1), !selectedLine || isLastLine),
    command("reading", "読み注釈を編集", "", () => openAnnotationEditor(selectedLine), !selectedLine?.text.trim()),
    command("remove", "台詞を削除", "", () => removeLine(selectedLine.id), !selectedLine || project.lines.length <= 1),
    command("missing", "未生成・変更済みの台詞を生成", "", generateAllMissing, !canGenerateMissing || queueCount > 0),
    command("settings", "設定と診断", "", openSettingsModal),
  ];

  const renderScriptLine = (line, index, sortable = {}) => {
    const voice = project.voices.find((item) => item.id === line.voiceId) || project.voices[0];
    const library = presetLibraries[voice?.apiProfileId];
    return (
      <ScriptLine
        line={line} index={index} sortable={sortable} voice={voice} voices={project.voices}
        presets={library?.presets || []}
        selected={selectedLine?.id === line.id} speaking={speakingLineId === line.id}
        canGenerate={Boolean(line.text.trim() && canGenerateVoice(voice))}
        aiBusy={Boolean(directorJobs[line.id])}
        isV5={model.irodori_version === 5 && !isDrama3Voice(voice)}
        textareaRef={sortable.overlay ? undefined : (node) => {
          if (node) {
            node.dataset.dialogueId = line.id;
            lineTextRefs.current.set(line.id, node);
          } else lineTextRefs.current.delete(line.id);
        }}
        onSelect={() => setSelectedLineId(line.id)}
        onTextChange={(text) => mutateLine(line.id, { text })}
        onTextSelection={(element) => rememberTextSelection('line:' + line.id, element)}
        onChangeVoice={(voiceId) => changeLineVoice(line.id, voiceId)}
        onApplyPreset={(preset) => mutateLine(line.id, preset ? applyCaptionPreset(preset) : { captionOverride: true, captionPresetId: null, captionPresetBaseline: null }, Boolean(preset))}
        onDuplicate={() => duplicateDialogue(line.id)}
        onAnnotateReading={() => openAnnotationEditor(line)}
        onCandidates={() => generateLineCandidates(line.id)}
        onRegenerate={() => regenerateLine(line.id)}
        onPlay={() => playLine(line.id)}
        onChooseTake={(takeId) => chooseLineTake(line.id, takeId)}
        onRemove={project.lines.length > 1 ? () => removeLine(line.id) : undefined}
        onEmoji={(event) => openEmojiPicker(event, { kind: "line", id: line.id })}
      />
    );
  };

  const catalogEntries = modelCatalog.length > 0
    ? modelCatalog
    : (bootstrap?.model_catalog || []);
  // Catalog IDs are the stable UI identity.  The source/path is only the
  // loader locator and changes when a catalog model is installed locally.
  const selectedCatalogEntry = findCatalogEntry(catalogEntries, modelSettings);
  const hasCustomModelSelection = Boolean(modelSettings.checkpoint && !selectedCatalogEntry);
  const modelSelectValue = selectedCatalogEntry?.id || (hasCustomModelSelection ? "__custom__" : "");

  return (
    <div className={view === "script" ? "app-shell production-shell" : "app-shell"}>
      <audio ref={audioRef} preload="auto" />
      <header className={view === "script" ? "topbar production-topbar" : "topbar"}>
        <div className="brand-block">
          <span className="brand-mark"><Waveform size={25} weight="bold" /></span>
          <div><strong>Irodori Studio</strong><small>LOCAL PRODUCTION CONSOLE</small></div>
        </div>
        <nav className="view-switcher" aria-label="主要ビュー">
          <button className={view === "script" ? "active" : ""} onClick={() => setView("script")} disabled={recorderRecording || (view === "training" && trainingMode === "recorder")}><FileText size={18} />生成</button>
          <button className={view === "tags" ? "active" : ""} onClick={() => setView("tags")} disabled={recorderRecording || (view === "training" && trainingMode === "recorder")}><ListNumbers size={18} />演技タグ</button>
          <button className={view === "voices" ? "active" : ""} onClick={() => openVoiceLibrary()} disabled={recorderRecording || (view === "training" && trainingMode === "recorder")}><UserSound size={18} />ボイス</button>
          <button className={view === "training" ? "active" : ""} onClick={() => { setTrainingMode("overview"); setView("training"); }} disabled={recorderRecording || (view === "training" && trainingMode === "recorder")}><GraduationCap size={18} />学習</button>
          {view === "script" && <button aria-label="ライブ読み上げ" title="ライブ読み上げ" onClick={() => setView("live")}><Broadcast size={17} /></button>}
        </nav>
        {view === "script" ? (
          <div className="production-header-controls">
            <button type="button" className="production-project" onClick={openProjectsModal} title="プロジェクト管理" aria-label={'プロジェクト管理 · ' + project.title}>
              <FolderOpen size={17} /><strong>{project.title}</strong><CaretDown size={12} />
            </button>
            <button className="production-model" onClick={() => setActiveModal("model")} aria-label="ベースモデルを設定" title={model.loaded ? model.name : "ベースモデル未ロード"}>
              <span className={'production-model-dot' + (model.loaded ? ' loaded' : '')} />
              <span>{model.loaded ? model.name : "TTSモデル"}</span><CaretDown size={12} />
            </button>
            <DirectorSelectors director={director} />
            <div className="production-header-actions">
              <IconButton label="プロジェクトを保存" onClick={saveProject} disabled={projectBusy || projectSaving}><FloppyDisk size={17} /></IconButton>
              <IconButton label="制作ファイルを書き出す" onClick={() => setActiveModal("export")}><Export size={17} /></IconButton>
              <IconButton
                label={sequenceActive || speakingLineId ? "再生停止" : "ここから連続再生"}
                onClick={sequenceActive || speakingLineId ? stopPlayback : () => playFrom(selectedLine?.id)}
                disabled={!selectedLine}
              >
                {sequenceActive || speakingLineId ? <Stop size={17} weight="fill" /> : <Play size={17} weight="fill" />}
              </IconButton>
              <details ref={productionAudioRef} className="production-audio">
                <summary className="icon-button" aria-label="再生音量と出力先" title="再生音量と出力先"><SpeakerHigh size={17} /></summary>
                <div className="production-audio-panel">
                  <PlaybackAudioControls devices={audioOutputs} outputDeviceId={audioOutputPreference.deviceId}
                    outputStatus={audioOutputStatus} onOutputChange={chooseAudioOutput} volume={playbackVolume} onVolumeChange={updatePlaybackVolume} />
                </div>
              </details>
              <IconButton label="コマンドパレット" onClick={() => setActiveModal("commands")}><Command size={17} /></IconButton>
              <IconButton label="設定と診断" onClick={openSettingsModal}><GearSix size={17} /></IconButton>
            </div>
          </div>
        ) : <div className="top-actions">
          <button className={`secondary-view-button ${view === "live" ? "active" : ""}`} onClick={() => setView("live")} disabled={recorderRecording || (view === "training" && trainingMode === "recorder")}><Broadcast size={17} />ライブ読み上げ</button>
          {view === "training" ? <span className="recorder-local-pill"><GraduationCap size={18} /><span><small>TRAINING WORKSPACE</small><strong>学習済みモデルを管理</strong></span></span> : <>
            <button className={`model-pill ${model.loaded ? "loaded" : ""}`} onClick={() => setActiveModal("model")} aria-label="ベースモデルを設定" disabled={recorderRecording}>
              <span className="model-state" />
              <span><small>{connection === "offline" ? "ベースモデル · API OFFLINE" : "ベースモデル"}</small><strong>{model.loaded ? model.name : "ベースモデルを選択"}</strong></span>
              <CaretDown size={16} />
            </button>
            <span className="queue-indicator"><Queue size={18} /><strong>{queueCount}</strong></span>
          </>}
          {view === "live" && <>
            <IconButton label="プロジェクト管理" onClick={openProjectsModal} disabled={recorderRecording}><FolderOpen size={20} /></IconButton>
            <IconButton label="プロジェクトを保存" onClick={saveProject} disabled={recorderRecording || projectBusy}><FloppyDisk size={20} /></IconButton>
          </>}
          <IconButton className="global-voice-button" label="ボイスライブラリ" onClick={() => openVoiceLibrary()} disabled={recorderRecording}><UserSound size={21} /></IconButton>
          <IconButton label="設定と診断" onClick={openSettingsModal} disabled={recorderRecording}><GearSix size={20} /></IconButton>
        </div>}
      </header>

      {view === "script" ? (
        <GenerationWorkspace
          left={<GenerationVoiceSidebar
            voices={project.voices} selectedVoiceId={selectedLine?.voiceId}
            onSelect={(voiceId) => {
              if (selectedLine) changeLineVoice(selectedLine.id, voiceId);
              else mutateProject((current) => ({ ...current, defaultVoiceId: voiceId }));
            }}
            onReorder={commitVoiceOrder}
            onAdd={() => { openVoiceLibrary(selectedLine?.voiceId); setAddVoiceOnOpen(true); }}
            onManage={() => openVoiceLibrary(selectedLine?.voiceId)}
            renderDefault={(voice) => (
              <button type="button" className="production-default-voice" aria-pressed={defaultVoiceId === voice.id}
                aria-label={'新規台詞の既定ボイス · ' + voice.name} title="新規台詞の既定に設定。再度押すと直前の台詞のボイスを使用"
                onClick={() => mutateProject((current) => ({ ...current, defaultVoiceId: voice.id === defaultVoiceId ? null : voice.id }))}>
                {defaultVoiceId === voice.id ? <Check size={13} weight="bold" /> : <Plus size={12} />}
              </button>
            )}
          />}
          right={selectedLine && <LineInspector
            line={selectedLine} voice={selectedLineVoice} model={model}
            index={project.lines.indexOf(selectedLine)}
            presetLibrary={presetLibraries[selectedLineVoice?.apiProfileId] || unavailableCaptionPresetLibrary}
            onPatch={(patch) => mutateLine(selectedLine.id, patch, !("actingDirection" in patch))}
            onAnnotateAI={() => annotateLine(selectedLine.id)}
            canAnnotateAI={canTagLine(selectedLine)} aiBusy={Boolean(directorJobs[selectedLine.id])}
          />}
          status={<>
            <span className="production-shortcuts"><kbd>Enter</kbd> 次へ <kbd>Shift+Enter</kbd> 改行 <kbd>Ctrl+Enter</kbd> 試聴 <kbd>Alt+Enter</kbd> AI <kbd>Ctrl+K</kbd> 操作</span>
            <span>{speakingLineId ? "再生中" : sequenceActive ? "連続再生を準備" : queueCount ? '生成中 ' + queueCount + '件' : generatedCount + '/' + productionLines.length + '台詞 生成済み'}</span>
            {Object.keys(directorJobs).length > 0 && <span>AIタグ処理中 {Object.keys(directorJobs).length}件</span>}
            <span>{projectSaving ? "保存中" : project === savedProject ? "保存済み" : "未保存"}</span>
            {connection === "offline" && <span role="alert">Studio API 未接続</span>}
            {toast && <span className={'production-feedback ' + toast.tone} role={toast.tone === "error" ? "alert" : undefined}>{toast.message}</span>}
          </>}
        >
          {({ toggleVoices, toggleSettings }) => <div className="production-editor">
            <div className="production-editor-toolbar">
              <div>{toggleVoices}<strong>台詞 <small>{project.lines.length}</small></strong></div>
              <div>
                <IconButton label="文章・文書をまとめて追加" onClick={() => setActiveModal("import")}><UploadSimple size={16} /></IconButton>
                <IconButton label="台詞を追加" onClick={() => addLine(selectedLine?.id)}><Plus size={17} /></IconButton>
                {toggleSettings}
              </div>
            </div>
            <SortableList
              items={project.lines}
              label="台詞"
              onReorder={(lines) => mutateProject((current) => ({ ...current, lines }))}
              renderItem={renderScriptLine}
              renderOverlay={(line, index) => renderScriptLine(line, index, { overlay: true })}
            />
            {project.lines.length === 0 && <button type="button" className="production-first-line" onClick={() => addLine()}>台詞を入力する</button>}
          </div>}
        </GenerationWorkspace>
      ) : view === "live" ? (
        <main className="live-workspace">
          <section className="live-console">
              <div className="live-header">
              <div><span className="eyebrow">LIVE READ-ALOUD</span><div className="heading-with-help"><h1>ライブ読み上げ</h1><ClickHelp label="ライブ読み上げ">入力した文章を順番に生成し、完成したものから自動再生します。</ClickHelp></div></div>
              <div className="live-header-actions">
                <div className="live-audio-controls">
                  <PlaybackAudioControls
                    devices={audioOutputs}
                    outputDeviceId={audioOutputPreference.deviceId}
                    outputStatus={audioOutputStatus}
                    onOutputChange={chooseAudioOutput}
                    volume={playbackVolume}
                    onVolumeChange={updatePlaybackVolume}
                  />
                </div>
                <button className="stop-button" onClick={stopLive}><Stop size={19} weight="fill" />読み上げを停止</button>
              </div>
            </div>
            <div className="live-composer">
              <div className="live-options">
                <div className="live-voice-option"><span>使用するボイス</span><VoiceSelect voices={project.voices} value={liveVoiceId} onChange={setLiveVoiceId} label="ライブ読み上げに使用するボイス" /></div>
                <div className="preset-tabs">{Object.entries(model.is_meanflow ? meanflowQualityPresets : QUALITY_PRESETS).slice(0, 3).map(([key, preset]) => <button key={key} className={livePreset === key ? "active" : ""} onClick={() => setLivePreset(key)}>{preset.label}<small>{preset.numSteps} steps</small></button>)}</div>
              </div>
              <div className="live-text-editor">
                <IrodoriTagTextarea
                  enabled={model.irodori_version === 5 && !isDrama3Voice(project.voices.find(v=>v.id===liveVoiceId))}
                  ref={liveTextRef}
                  value={liveInput}
                  onValueChange={setLiveInput}
                  onSelect={(event) => rememberTextSelection("live", event.currentTarget)}
                  onKeyUp={(event) => rememberTextSelection("live", event.currentTarget)}
                  onKeyDown={(event) => {
                    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) return;
                    event.preventDefault();
                    if (canGenerateLive) enqueueLive(liveInput);
                  }}
                  placeholder="今すぐ読ませる文章を入力。Enterでキューへ、Shift+Enterで改行。"
                  autoFocus
                />
                {!(model.irodori_version === 5 && !isDrama3Voice(project.voices.find(v=>v.id===liveVoiceId))) && <button
                  type="button"
                  className="emoji-trigger"
                  title="演技記号を挿入"
                  aria-label="演技記号を挿入"
                  aria-haspopup="dialog"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={(event) => openEmojiPicker(event, { kind: "live" })}
                ><Smiley size={23} /></button>}
                <button
                  type="button"
                  className="emoji-trigger reading-trigger"
                  title="読み注釈を編集"
                  aria-label="読み注釈を編集"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={openLiveAnnotationEditor}
                ><ListNumbers size={21} /></button>
              </div>
              <CaptionPresetButtons value={liveCaption} onChange={setLiveCaption} disabled={!model.use_caption_condition} />
              <div className="live-submit-row"><span><Lightning size={18} weight="fill" />Enterで読み上げキューへ追加</span><button onClick={() => enqueueLive(liveInput)} disabled={!liveInput.trim() || !canGenerateLive}><MicrophoneStage size={20} />読み上げる</button></div>
            </div>
            <div className="live-history">
              <header><strong>読み上げ履歴</strong><span>{liveItems.length}件</span></header>
              {liveItems.length === 0 ? <div className="empty-live"><Broadcast size={32} /><strong>読み上げキューは空です</strong><span>上の入力欄から最初のメッセージを送ってください。</span></div> : liveItems.map((item) => (
                <article key={item.id} className={speakingLineId === item.id ? "speaking" : ""}>
                  <span className="live-state">{item.status === "running" ? <SpinnerGap className="spin" size={18} /> : item.status === "ready" ? <Check size={18} /> : item.status === "failed" ? <WarningCircle size={18} /> : <Queue size={18} />}</span>
                  <div><strong>{item.text}</strong><small>{QUALITY_PRESETS[item.preset]?.label} · {formatDuration(item.duration)}{item.segmentsTotal > 1 ? ` · ${item.segmentsReady || 0}/${item.segmentsTotal} セグメント` : ""}</small>{item.error && <small className="line-error">{item.error}</small>}</div>
                  {item.status === "ready" && item.audioFile && <IconButton label="もう一度再生" onClick={() => replayLiveItem(item)}><Play size={18} weight="fill" /></IconButton>}
                  {["failed", "cancelled"].includes(item.status) && <IconButton label="もう一度生成" onClick={() => queueLiveItem(item)}><ArrowsClockwise size={18} /></IconButton>}
                </article>
              ))}
            </div>
          </section>
          <aside className="live-side-panel">
            <div className="on-air-card"><span className="on-air-dot" /><small>LIVE OUTPUT</small><strong>{speakingLine ? "読み上げ中" : "待機中"}</strong><p>{speakingLine?.text || "読み上げ待機中です"}</p></div>
            <div className="hotkey-card"><h3>ライブ読み上げショートカット</h3><dl><div><dt>Enter</dt><dd>キューへ追加</dd></div><div><dt>Shift + Enter</dt><dd>改行</dd></div><div><dt>Esc</dt><dd>再生停止</dd></div></dl></div>
            <div className="system-card"><h3>エンジン</h3><p><Cpu size={18} />{model.cuda?.name || model.model_device || "未接続"}</p><p><HardDrive size={18} />{model.cuda ? `${model.cuda.allocated_gb} GB 使用中` : "GPU情報なし"}</p><p><Queue size={18} />{queueCount}件を処理中</p></div>
          </aside>
        </main>
      ) : view === "tags" ? (
        <TagWorkspace notify={notify} onInsertTag={selectedLine ? insertCatalogTag : undefined} />
      ) : view === "voices" ? (
        <VoiceWorkspace
          voices={project.voices}
          selectedVoiceId={selectedVoiceId}
          startCreating={addVoiceOnOpen}
          trainedModels={trainedModels}
          voiceSaveState={voiceSaveState}
          serverVoiceProfiles={serverVoiceProfiles}
          runtimeCapabilities={model.loaded ? model : null}
          onSelectVoice={setSelectedVoiceId}
          onCreateVoice={createVoice}
          onUpdateVoice={updateVoiceById}
          onChangeThumbnail={changeVoiceThumbnail}
          onRenameVoice={renameVoiceById}
          onDeleteVoice={deleteVoiceById}
          onReorderVoices={commitVoiceOrder}
          onSave={() => persistVoiceLibrary({ announce: true })}
          onAddTrainedModel={useTrainedSpeakerModel}
          onApplyTrainedModel={applyTrainedLoraModel}
          onChoosePath={choosePath}
          notify={notify}
        />
      ) : (
        <TrainingWorkspace
          bootstrap={bootstrap}
          notify={notify}
          onModelUnloaded={() => setModel({ loaded: false })}
          voices={project.voices}
          mode={trainingMode}
          onModeChange={setTrainingMode}
          onRecordingStateChange={setRecorderRecording}
          onUseTrainedModel={useTrainedSpeakerModel}
          onApplyTrainedModel={applyTrainedLoraModel}
          datasetId={learningDatasetId}
          onDatasetIdChange={setLearningDatasetId}
          playbackVolume={playbackVolume}
          outputDeviceId={audioOutputPreference.deviceId}
        />
      )}

      {view !== "script" && toast && <div className={'toast ' + toast.tone} key={toast.id}>{toast.tone === "error" ? <WarningCircle size={20} /> : <Check size={20} />}{toast.message}</div>}
      {activeModal === "commands" && <CommandPalette commands={commands} onClose={() => setActiveModal(null)} />}
      <EmojiPicker picker={emojiPicker} expanded={emojiExpanded} onExpandedChange={setEmojiExpanded} onSelect={insertEmoji} onClose={() => setEmojiPicker(null)} />

      {activeModal === "model" && <Modal title="ベースモデル" eyebrow="BASE MODEL · LOCAL RUNTIME" onClose={() => setActiveModal(null)} wide>
        <div className="model-layout">
          <section className="form-stack">
            <div className="model-field-with-help">
            <label htmlFor="base-model-select">
              <span>ベースモデル</span>
              <select
                id="base-model-select"
                value={modelSelectValue}
                onChange={(event) => {
                  const value = event.target.value;
                  const entry = catalogEntries.find((item) => item.id === value);
                  if (entry) {
                    selectCatalogModel(entry);
                  } else if (value === "") {
                    setModelSettings((current) => ({ ...current, checkpoint: "", localPath: "" }));
                  }
                }}
              >
                <option value="">モデルを選択してください</option>
                {catalogEntries.map((entry) => (
                  <option key={entry.id} value={entry.id} disabled={entry.supported === false || entry.available === false || entry.status === "error"}>
                    {entry.name || entry.id}{isDrama3CatalogEntry(entry) ? " · Drama3" : entry.tier === "community" ? " · コミュニティ提供" : ""} · {entry.cached ? "キャッシュ済み" : entry.installed ? "ローカル" : entry.available ? "利用可能" : entry.status || "Hugging Face"}{entry.supported === false || entry.available === false || entry.status === "error" ? "（非対応）" : ""}
                  </option>
                ))}
                {hasCustomModelSelection && (
                  <option value="__custom__">カスタムモデル · {modelSettings.checkpoint}</option>
                )}
              </select>
              {selectedCatalogEntry && !selectedCatalogEntry.supported && (
                <p className="model-compatibility" role="alert">
                  <WarningCircle size={16} />
                  {selectedCatalogEntry.compatibility_message || "このモデルは現在の環境では利用できません"}
                </p>
              )}
            </label>
            <ClickHelp label="ベースモデル">台本生成とライブ読み上げの土台になるIrodori-TTSモデルを選択します。学習済みボイスとは別の設定です。</ClickHelp>
            </div>
            <details className="custom-model-settings">
              <summary>詳細設定 · カスタムRepository / ローカルチェックポイント</summary>
              <label>
                <span>Hugging Face Repository またはチェックポイント</span>
                <input
                  value={modelSettings.localPath ? "" : modelSettings.checkpoint || ""}
                  placeholder="Aratako/Irodori-TTS-v4.1-Small"
                  onChange={(event) => setModelSettings((current) => ({
                    ...current,
                    checkpoint: event.target.value,
                    localPath: "",
                  }))}
                />
              </label>
              <button
                type="button"
                className="secondary-button"
                onClick={() => choosePath("checkpoint", false, ([path]) => setModelSettings((current) => ({
                  ...current,
                  checkpoint: path,
                  localPath: path,
                })))}
              >
                <FolderOpen size={18} />ローカルチェックポイントを選択
              </button>
            </details>
            {modelSettings.engine === DRAMA3_ENGINE && <label className="drama3-runtime-inline"><span>Drama3 runtime path（任意）</span><input value={drama3RuntimePath} placeholder="空欄: backendの既定値" onChange={(event) => setDrama3RuntimePath(event.target.value)} onBlur={() => updateDrama3RuntimePath(drama3RuntimePath)} /><small>Drama3のGGUF runtimeはIrodoriの設定と別に保持します。</small></label>}
            {modelSettings.engine === DRAMA3_ENGINE && <p className="model-selection-warning">Drama3ではIrodoriの話速・ステップ数・caption・CFG・LoRA・duration・speaker条件は無効です。保存済みのIrodori値は保持されます。</p>}
            <div className="form-grid"><label><span>モデルデバイス</span><select value={modelSettings.modelDevice} disabled={modelSettings.engine === DRAMA3_ENGINE} title={modelSettings.engine === DRAMA3_ENGINE ? "Drama3 runtime側の設定を使用します" : undefined} onChange={(event) => setModelSettings({ ...modelSettings, modelDevice: event.target.value })}>{(bootstrap?.devices || ["cuda", "cpu"]).map((device) => <option key={device}>{device}</option>)}</select></label><label><span>モデル精度</span><select value={modelSettings.modelPrecision} disabled={modelSettings.engine === DRAMA3_ENGINE} title={modelSettings.engine === DRAMA3_ENGINE ? "Drama3 runtime側の設定を使用します" : undefined} onChange={(event) => setModelSettings({ ...modelSettings, modelPrecision: event.target.value })}>{(bootstrap?.precisions?.[modelSettings.modelDevice] || ["fp32", "bf16"]).map((precision) => <option key={precision}>{precision}</option>)}</select></label><label><span>Codecデバイス</span><select value={modelSettings.codecDevice} disabled={modelSettings.engine === DRAMA3_ENGINE} title={modelSettings.engine === DRAMA3_ENGINE ? "Drama3 runtime側の設定を使用します" : undefined} onChange={(event) => setModelSettings({ ...modelSettings, codecDevice: event.target.value })}>{(bootstrap?.devices || ["cuda", "cpu"]).map((device) => <option key={device}>{device}</option>)}</select></label><label><span>Codec精度</span><select value={modelSettings.codecPrecision} disabled={modelSettings.engine === DRAMA3_ENGINE} title={modelSettings.engine === DRAMA3_ENGINE ? "Drama3 runtime側の設定を使用します" : undefined} onChange={(event) => setModelSettings({ ...modelSettings, codecPrecision: event.target.value })}>{(bootstrap?.precisions?.[modelSettings.codecDevice] || ["fp32", "bf16"]).map((precision) => <option key={precision}>{precision}</option>)}</select></label></div>
            <div className="modal-actions"><button className="secondary-button" onClick={async () => { await api.unloadModel(); setModel({ loaded: false }); }} disabled={!model.loaded || modelLoading}>アンロード</button><button className="primary-button" onClick={handleLoadModel} disabled={modelLoading || !modelSettings.checkpoint || Boolean(selectedCatalogEntry && (selectedCatalogEntry.supported === false || selectedCatalogEntry.available === false || selectedCatalogEntry.status === "error"))} title={selectedCatalogEntry && (selectedCatalogEntry.supported === false || selectedCatalogEntry.available === false || selectedCatalogEntry.status === "error") ? selectedCatalogEntry.compatibility_message || selectedCatalogEntry.error || "このモデルは現在の環境では利用できません" : undefined}>{modelLoading ? <SpinnerGap className="spin" size={20} /> : <Cpu size={20} />}{modelLoading ? "ロード中…" : "ベースモデルをロード"}</button></div>
          </section>
          <aside className="runtime-summary"><span className={`runtime-icon ${model.loaded ? "loaded" : ""}`}><Cpu size={30} /></span><small>{model.loaded ? "READY" : "NOT LOADED"}</small><h3>{model.loaded ? model.name : "ベースモデル未選択"}</h3>{model.loaded ? <dl><div><dt>Parameters</dt><dd>{model.parameter_count ? `${(model.parameter_count / 1e6).toFixed(0)}M` : "—"}</dd></div><div><dt>Voice Design</dt><dd>{model.use_caption_condition ? "対応" : "非対応"}</dd></div><div><dt>Speaker</dt><dd>{model.use_speaker_condition ? "対応" : "非対応"}</dd></div><div><dt>Duration</dt><dd>{model.use_duration_predictor ? "自動" : "固定"}</dd></div><div><dt>VRAM</dt><dd>{model.cuda ? `${model.cuda.allocated_gb} GB` : "—"}</dd></div></dl> : <p>チェックポイントと実行デバイスを選び、ベースモデルをメモリへロードしてください。</p>}</aside>
        </div>
      </Modal>}

      {activeModal === "import" && <Modal title="文章を台本へ取り込む" eyebrow="TEXT IMPORT" onClose={() => { setImportPreview(null); setActiveModal(null); }}>
        <div className="modal-help-row"><ClickHelp label="文章を台本へ取り込む">TXT / Markdownを読み込み、内容を確認してから1行1単位で追加します。DOCX / PDFは別の依存構成で対応予定です。</ClickHelp></div>
        <label className="inline-file-button"><UploadSimple size={18} />{importFileBusy ? "読み込み中…" : "TXT / Markdownを選択"}<input type="file" accept=".txt,.md,text/plain,text/markdown" onChange={handleImportFile} disabled={importFileBusy} hidden /></label>
        <textarea className="large-textarea" rows="12" value={importText} onChange={(event) => { setImportText(event.target.value); setImportPreview(null); }} placeholder={'最初の文章を入力します。\n次の文章は改行して入力します。'} />
        <div className="import-preview-summary"><strong>{(importPreview?.lines || splitImportedText(importText).map((line) => line.text)).length}行</strong><span>プレビュー後に確定します</span></div>
        {importPreview?.warnings?.length > 0 && <ul className="modal-description">{importPreview.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>}
        <div className="modal-actions"><button className="secondary-button" onClick={() => { setImportPreview(null); setActiveModal(null); }}>キャンセル</button><button className="primary-button" onClick={() => { const lines = splitImportedText(importPreview ? toImportedText(importPreview) : importText, importDefaults); if (lines.length) { mutateProject((current) => ({ ...current, lines: [...current.lines, ...lines] })); focusLine(lines[0].id); setImportText(""); setImportPreview(null); setActiveModal(null); notify(`${lines.length}行を追加しました`, "success"); } }} disabled={!importText.trim() || importFileBusy || !importDefaults}><Plus size={19} />台本へ追加</button></div>
      </Modal>}

      {activeModal === "annotations" && annotationTarget && <Modal title="読み注釈" eyebrow="READING ANNOTATIONS" onClose={() => { setAnnotationTarget(null); setAnnotationDetected([]); setActiveModal(null); }} wide>
        <div className="modal-help-row"><ClickHelp label="読み注釈">表示原文は変更せず、選択した読みだけを合成時に適用します。</ClickHelp></div>
        <p className="modal-description annotation-warning">文章を編集すると一致しない注釈は自動で破棄されます。</p>
        <div className="annotation-source-preview">{annotationTarget.text}</div>
        {annotationBusy ? <div className="empty-state"><SpinnerGap className="spin" size={24} />候補を検出しています…</div> : annotationDetected.length === 0 ? <div className="empty-state"><ListNumbers size={28} />候補はありません。数字・日付・時刻などを含む文章を確認してください。</div> : <div className="annotation-list">{annotationDetected.map((annotation, index) => <div className="annotation-row" key={`${annotation.start}-${annotation.end}-${annotation.surface}`}><div><strong>{annotation.surface}</strong><small>{annotation.kind === "heteronym" ? "同形異音" : annotation.kind === "numeric" ? "数字・単位" : "英単語"} · {annotation.start}–{annotation.end}</small></div><select aria-label={`${annotation.surface}の読み候補`} value={annotationChoices[index] || ""} onChange={(event) => setAnnotationChoices((current) => ({ ...current, [index]: event.target.value }))}><option value="">選択してください</option>{(annotation.candidates || []).map((candidate) => <option key={`${candidate.reading}-${candidate.label || ""}`} value={candidate.reading}>{candidate.reading}{candidate.label ? `（${candidate.label}）` : ""}</option>)}</select><button className="secondary-button" onClick={() => applyAnnotation(annotation, index)} disabled={!annotationChoices[index] && !annotation.candidates?.[0]?.reading}>適用</button></div>)}</div>}
        <div className="modal-actions"><button className="secondary-button" onClick={() => { setAnnotationTarget(null); setActiveModal(null); }}>閉じる</button></div>
      </Modal>}

      {activeModal === "projects" && <Modal title="プロジェクト管理" eyebrow="PROJECTS" onClose={() => setActiveModal(null)} scrollable>
        <section className="project-create-panel">
          <div className="project-create-heading">
            <span><FolderPlus size={22} /></span>
            <div><strong>新しいプロジェクト</strong><ClickHelp label="新しいプロジェクト">名前を付けて、空の台本から制作を始めます。</ClickHelp></div>
          </div>
          <div className="project-create-form">
            <input
              value={newProjectName}
              aria-label="新しいプロジェクト名"
              placeholder="プロジェクト名"
              onChange={(event) => setNewProjectName(event.target.value)}
              onKeyDown={(event) => { if (event.key === "Enter" && !projectBusy) createProject(); }}
            />
            <IconButton className="resource-create-button" tone="primary" label="新しいプロジェクトを作成" onClick={createProject} disabled={projectBusy || !newProjectName.trim()}>
              {projectBusy ? <SpinnerGap className="spin" size={19} /> : <Plus size={19} />}
            </IconButton>
          </div>
        </section>
        <div className="project-list-heading"><strong>プロジェクト一覧</strong><span>{savedProjects.length}件</span></div>
        <div className="saved-projects">
          {savedProjects.length ? savedProjects.map((saved) => {
            const isCurrent = saved.storage_name === activeProjectName;
            return <article className={`saved-project-card ${isCurrent ? "current" : ""}`} key={saved.storage_name || saved.filename}>
              <span className="saved-project-icon"><FileText size={22} /></span>
              <span className="saved-project-info"><strong>{saved.name}</strong><small>{new Date(saved.updated_at * 1000).toLocaleString("ja-JP")} 更新</small></span>
              <span className="saved-project-actions">
                {isCurrent
                  ? <span className="current-project-badge"><Check size={15} />開いています</span>
                  : <IconButton label={`${saved.name}を開く`} onClick={() => loadSavedProject(saved)} disabled={projectBusy}><FolderOpen size={17} /></IconButton>}
                <IconButton label={`${saved.name}の名前を変更`} onClick={() => openProjectRename(saved)} disabled={projectBusy}><PencilSimple size={17} /></IconButton>
                <IconButton label={`${saved.name}を削除`} tone="danger" onClick={() => setProjectDeleteTarget(saved)} disabled={projectBusy}><Trash size={17} /></IconButton>
              </span>
            </article>;
          }) : <div className="empty-state"><FolderOpen size={30} /><span>まだプロジェクトがありません。<br />上の欄から新しく作成できます。</span></div>}
        </div>
      </Modal>}

      {projectRenameTarget && <NameDialog
        title="プロジェクト名を変更"
        eyebrow="PROJECT NAME"
        description="表示名とStudio内の保存名を一緒に変更します。台本と生成済み音声はそのまま維持されます。"
        label="プロジェクト名"
        value={projectRenameName}
        onChange={setProjectRenameName}
        onSubmit={renameProject}
        onClose={() => setProjectRenameTarget(null)}
        submitLabel="名前を変更"
        busy={projectBusy}
        disabled={!projectRenameName.trim() || projectRenameName.trim() === String(projectRenameTarget.name || "").trim()}
      />}

      {projectDeleteTarget && <ConfirmDialog
        title={`「${projectDeleteTarget.name}」を削除しますか？`}
        eyebrow="DELETE PROJECT"
        description="このプロジェクトと、ほかのプロジェクトから参照されていない生成済み音声を削除します。この操作は元に戻せません。"
        onConfirm={() => deleteSavedProject(projectDeleteTarget)}
        onClose={() => setProjectDeleteTarget(null)}
        busy={projectBusy}
      />}

      {activeModal === "settings" && <Modal title="設定と診断" eyebrow="STUDIO SETTINGS" onClose={() => setActiveModal(null)} wide scrollable>
        <div className="settings-layout">
          <DirectorSettings director={director} />
          <BackendManager
            status={bootstrap?.backend}
            tools={diagnostics?.environment}
            busy={backendBusy}
            onInstall={handleBackendInstall}
            onRepair={handleBackendRepair}
            onUpdate={handleBackendUpdate}
            onModeChange={updateBackendMode}
            onValidateExternalPath={validateExternalBackendPath}
            onApplyExternalPath={applyExternalBackendPath}
            onTorchBackendChange={updateTorchBackend}
          />
          <ModelManagerPanel
            modelSettings={modelSettings}
            setModelSettings={setModelSettings}
            model={model}
            modelLoading={modelLoading}
            bootstrap={bootstrap}
            modelCatalog={modelCatalog}
            onSelectCatalogEntry={selectCatalogModel}
            onRefreshCatalog={refreshModelCatalog}
            onLoad={handleLoadModel}
            onUnload={async () => { await api.unloadModel(); setModel({ loaded: false }); await refreshDiagnostics(); }}
            onChooseLocal={(applyPath) => choosePath("checkpoint", false, ([path]) => applyPath(path))}
            onUpdateHuggingFaceHome={updateHuggingFaceHome}
            drama3RuntimePath={drama3RuntimePath}
            onUpdateDrama3RuntimePath={updateDrama3RuntimePath}
          />
          <section className="settings-card reader-api-settings">
             <header><div><span className="eyebrow">LOCAL READER API</span><div className="heading-with-help"><h3>Chrome Reader接続</h3><ClickHelp label="Chrome Reader接続">Reader拡張機能へは専用のBearerトークンと限定surfaceだけを公開します。通常の /api は拡張機能から利用できません。</ClickHelp></div></div><span className="status-badge ready">127.0.0.1のみ</span></header>
            <dl><div><dt>状態</dt><dd>{bootstrap?.reader_api?.configured ? "トークン設定済み" : "未設定"}</dd></div><div><dt>許可Origin</dt><dd>{(bootstrap?.reader_api?.allowed_origins || []).join(", ") || "未登録（拡張機能のOriginを環境変数で設定）"}</dd></div></dl>
            {!readerToken && bootstrap?.reader_api?.configured && <label><span>現在のReaderトークン（再生成時のみ）</span><input type="password" value={readerCurrentToken} onChange={(event) => setReaderCurrentToken(event.target.value)} autoComplete="off" /></label>}
            <div className="modal-actions"><button className="secondary-button" onClick={rotateReaderToken} disabled={readerAuthBusy || (bootstrap?.reader_api?.configured && !readerToken && !readerCurrentToken)}>{readerAuthBusy ? <SpinnerGap className="spin" size={18} /> : <Lightning size={18} />}トークンを再生成</button>{readerToken && <button className="secondary-button" onClick={async () => { try { if (!navigator.clipboard) throw new Error("clipboard unavailable"); await navigator.clipboard.writeText(readerToken); notify("トークンをクリップボードへコピーしました", "success"); } catch { notify("コピーできませんでした。表示中の値を手動でコピーしてください", "error"); } }}>トークンをコピー</button>}</div>
            {readerToken && <textarea className="large-textarea" rows="2" readOnly value={readerToken} aria-label="Readerトークン" />}
          </section>
          <BackendDiagnostics diagnostics={diagnostics} />
        </div>
      </Modal>}

      {activeModal === "export" && (
        <Modal title="動画・配信用パッケージ" eyebrow="PRODUCTION EXPORT" onClose={() => setActiveModal(null)} wide>
          <div className="export-layout">
            <section>
              <div className="export-readiness">
                <span className={staleOrMissing.length || !productionLines.length ? "warning" : "ready"}>
                  {staleOrMissing.length || !productionLines.length ? <WarningCircle size={25} /> : <Check size={25} />}
                </span>
                <div>
                  <strong>{!productionLines.length
                    ? "読み上げ文章を入力してください"
                    : staleOrMissing.length ? `${staleOrMissing.length}行の生成が必要です` : "すべて書き出せます"}</strong>
                  <p>{generatedCount}/{productionLines.length}行 · 音声 {formatDuration(estimatedProjectSeconds(productionLines))}</p>
                </div>
                {staleOrMissing.length > 0 && (
                  <button className="secondary-button" onClick={generateAllMissing} disabled={!canGenerateMissing || queueCount > 0}>
                    <MagicWand size={18} />不足分を生成
                  </button>
                )}
              </div>
              <label className="gap-setting"><span>行間の無音</span><input type="range" min="0" max="2000" step="50" value={project.exportSettings.gapMs} onChange={(event) => mutateProject((current) => ({ ...current, exportSettings: { ...current.exportSettings, gapMs: Number(event.target.value) } }))} /><strong>{project.exportSettings.gapMs} ms</strong></label>
              <div className="export-checks">{[["includeMaster", "連結したmaster.wav", "動画編集・配信素材の完成音声", VideoCamera], ["includeSrt", "SRT字幕", "一般的な動画編集ソフト向け", FileText], ["includeVtt", "WebVTT字幕", "Web配信・プレイヤー向け", FileText], ["includeCsv", "CSVタイムライン", "開始・終了・声・シードを記録", ListNumbers]].map(([key, title, detail, Icon]) => <div className="export-check-option" key={key}><label htmlFor={`export-${key}`}><input id={`export-${key}`} type="checkbox" checked={project.exportSettings[key]} onChange={(event) => mutateProject((current) => ({ ...current, exportSettings: { ...current.exportSettings, [key]: event.target.checked } }))} /><Icon size={21} /><span><strong>{title}</strong></span></label><ClickHelp label={title}>{detail}</ClickHelp></div>)}</div>
            </section>
            <aside className="package-preview"><span className="package-icon"><Export size={31} /></span><h3>ZIPに含まれるもの</h3><ul><li>行ごとのPCM WAV</li><li>連結済みマスター音声</li><li>SRT / VTT字幕</li><li>タイムライン情報</li><li>FFmpeg concatリスト</li><li>再編集用のプロジェクトデータ</li></ul><button className="primary-button" onClick={exportProduction} disabled={exportBusy || !productionLines.length || staleOrMissing.length > 0}>{exportBusy ? <SpinnerGap className="spin" size={20} /> : <DownloadSimple size={20} />}{exportBusy ? "準備中…" : "制作パッケージを保存"}</button>
            </aside>
          </div>
        </Modal>
      )}
    </div>
  );
}

export { App };
