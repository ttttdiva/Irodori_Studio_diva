import palette from "../studio_backend/irodori_emojis.json" with { type: "json" };

export const EMOJI_PALETTE = palette;

export const FEATURED_EMOJI = EMOJI_PALETTE.filter((item) => item.featured);

export const CAPTION_PRESETS = [
  { id: "neutral", label: "自然", caption: "感情を強調せず、自然な会話の速さと距離で話す" },
  { id: "joy", label: "喜び", caption: "喜びがあふれる、明るく弾む声で楽しそうに話す" },
  { id: "sadness", label: "悲しみ", caption: "深い悲しみを抑えながら、低く弱い声で静かに話す" },
  { id: "anger", label: "怒り", caption: "強い怒りと不満を込め、鋭くはっきりした口調で話す" },
  { id: "surprise", label: "驚き", caption: "予想外の出来事に驚き、感嘆を込めて大きく反応する" },
  { id: "whisper", label: "囁き", caption: "すぐ近くの相手だけに届く、息を抑えた静かな囁き声で話す" },
  { id: "tender", label: "優しく", caption: "相手を安心させるように、包み込むような優しい声で話す" },
  { id: "fast", label: "早口", caption: "明瞭さを保ちながら、内容を急いで伝えるようにテンポよく話す" },
  { id: "relaxed", label: "穏やか", caption: "肩の力を抜き、落ち着いた柔らかな声でゆったり話す" },
];

export function insertAtSelection(text, insertion, selectionStart, selectionEnd) {
  const source = String(text ?? "");
  const start = Number.isInteger(selectionStart) ? Math.max(0, Math.min(selectionStart, source.length)) : source.length;
  const end = Number.isInteger(selectionEnd) ? Math.max(start, Math.min(selectionEnd, source.length)) : start;
  return {
    text: `${source.slice(0, start)}${insertion}${source.slice(end)}`,
    caret: start + insertion.length,
  };
}
