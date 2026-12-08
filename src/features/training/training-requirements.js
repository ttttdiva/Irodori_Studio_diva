export function getTrainingVramWarning({
  method,
  device,
  precision,
  totalVramGb,
  recommendedVramGb,
}) {
  if (!String(device).toLowerCase().startsWith("cuda")) return null;

  const total = Number(totalVramGb);
  const methodRecommendations = recommendedVramGb?.[method] || {};
  const recommended = Number(methodRecommendations[precision] ?? methodRecommendations.bf16);
  const nominalTotal = Math.round(total);
  if (!Number.isFinite(total) || !Number.isFinite(recommended) || nominalTotal >= recommended) {
    return null;
  }

  return {
    method,
    totalVramGb: total,
    recommendedVramGb: recommended,
  };
}

export function getTrainingCheckpointWarning(checkpoint) {
  const source = String(checkpoint || "").trim();
  if (/\.pt$/i.test(source)) return "この.ptの構成は事前に確認できません。互換Smallのsafetensorsまたは確認済みHubモデルを選択してください。";
  const knownIncompatible = /^Aratako\/Irodori-TTS-/i.test(source)
    && /Large|Quantized|MeanFlow|-MF(?:\/|$)|-v[23](?:-|\/|$)/i.test(source);
  if (!source || knownIncompatible) return "Studioの学習にはv4 / v4.1 Smallのフル精度モデルを選択してください。Large・量子化・MeanFlow・v2/v3はこの学習設定では使用できません。";
  // The backend checks local safetensors and existing HF cache metadata for
  // custom repositories. Their names alone must not disable compatible Small.
  return null;
}
