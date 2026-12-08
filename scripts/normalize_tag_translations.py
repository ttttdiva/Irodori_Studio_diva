"""Curated speech-direction glossary and deterministic repair of v5 tag Japanese.

Keeps the official English key and tier unchanged. Composes recognized
acoustic terms; retains the existing machine translation for unfamiliar
phrases, with narrow contextual corrections. It is not human proofreading.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

# Standalone emotion/acting directions and high-impact mistranslations.
EXACT = {
    "abrupt": "唐突に", "abrupt cutoff": "急に声を途切れさせる",
    "accusatory": "責めるように", "admiring": "感心して",
    "affectionate": "愛情を込めて", "aggressive": "攻撃的に",
    "agitated": "落ち着かず", "agreeable": "快く応じるように",
    "airy": "軽やかに", "alarmed": "はっとして", "aloof": "よそよそしく",
    "amazed": "びっくりして", "amused": "面白がって",
    "analytical": "分析するように", "angry": "怒って", "anguished": "苦しげに",
    "animated": "生き生きと", "annoyed": "苛立って", "anxious": "不安げに",
    "apologetic": "申し訳なさそうに", "appreciative": "感謝を込めて",
    "apprehensive": "心配そうに", "approving": "賛同するように",
    "assertive": "はっきり主張するように", "assured": "自信を持って",
    "astonished": "仰天して", "attentive": "注意深く", "authoritative": "威厳を持って",
    "awed": "感嘆して", "awestruck": "圧倒されたように",
    "baffled": "戸惑って", "bashful": "恥ずかしそうに", "bemused": "困惑気味に",
    "bewildered": "当惑して", "bitter": "苦々しく", "boastful": "自慢げに",
    "boisterous": "にぎやかに", "booming": "響き渡る声で", "bouncy": "弾むように",
    "breathily": "息混じりに", "breathless": "息を切らして", "breathy": "息混じりに",
    "calm": "落ち着いて", "casual": "気軽に", "cautious": "慎重に",
    "cheerful": "明るく陽気に", "cold": "冷たく", "composed": "冷静に",
    "concerned": "心配そうに", "confident": "自信を持って", "confused": "困惑して",
    "contemptuous": "軽蔑するように", "curious": "興味深そうに",
    "defensive": "身を守るように", "delighted": "大喜びして",
    "desperate": "必死に", "determined": "決意を込めて", "disappointed": "落胆して",
    "dismissive": "突き放すように", "doubtful": "疑わしげに", "dry": "淡々と",
    "earnest": "真摯に", "eager": "待ちきれない様子で", "embarrassed": "照れくさそうに",
    "emotional": "感情を込めて", "encouraging": "励ますように",
    "energetic": "元気よく", "enthusiastic": "熱心に", "excited": "興奮して",
    "exasperated": "うんざりして", "exhausted": "疲れ果てて", "fearful": "おびえて",
    "firm": "きっぱりと", "flustered": "慌てて", "fond": "親しみを込めて",
    "frustrated": "もどかしそうに", "gentle": "優しく", "gently": "優しく",
    "grateful": "感謝して", "grim": "険しい口調で", "guilty": "罪悪感をにじませて",
    "happy": "嬉しそうに", "hesitant": "ためらいがちに", "hopeful": "期待を込めて",
    "hushed": "声をひそめて", "impatient": "もどかしげに", "indignant": "憤慨して",
    "inquisitive": "問いかけるように", "irritated": "苛立って", "joyful": "喜びを込めて",
    "kind": "親切に", "lively": "活発に", "lonely": "寂しそうに", "melancholic": "物憂げに",
    "mischievous": "いたずらっぽく", "mocking": "あざけるように", "nervous": "緊張して",
    "neutral": "中立的に", "nostalgic": "懐かしむように", "ominous": "不穏な調子で",
    "outraged": "激怒して", "pained": "痛ましげに", "panicked": "取り乱して",
    "patient": "辛抱強く", "pensive": "物思いにふけるように", "playful": "おどけて",
    "playfully": "おどけて", "pleading": "懇願するように", "polite": "丁寧に",
    "proud": "誇らしげに", "puzzled": "不思議そうに", "questioning": "問いかけるように",
    "quiet": "静かに", "quietly": "静かに", "reassuring": "安心させるように",
    "reflective": "思い返すように", "relaxed": "くつろいで", "relieved": "ほっとして",
    "reluctant": "気が進まなそうに", "resigned": "諦めたように", "respectful": "敬意を込めて",
    "sad": "悲しげに", "sarcastic": "皮肉っぽく", "scared": "怖がって",
    "serious": "真剣に", "shaky": "震えながら", "shocked": "衝撃を受けて",
    "shy": "恥ずかしそうに", "sincere": "誠実に", "skeptical": "疑い深く",
    "sleepy": "眠そうに", "solemn": "厳かに", "soothing": "なだめるように",
    "startled": "はっと驚いて", "stern": "厳しく", "strained": "力んだように",
    "surprised": "驚いて", "sympathetic": "同情を込めて", "tearful": "涙声で",
    "teasing": "からかうように", "tense": "緊張して", "thoughtful": "考え込むように",
    "tired": "疲れた様子で", "trembling": "震えるように", "uncertain": "自信なさげに",
    "urgent": "切迫して", "warm": "温かみを込めて", "warmly": "温かく",
    "wavering": "揺らぐように", "weary": "疲れた様子で", "wistful": "物寂しげに",
    "wry": "皮肉を含んで", "wryly": "皮肉を含んで",
    "measured narration": "落ち着いた一定の調子のナレーション",
    "calm narrative tone": "落ち着いた語り口", "audible breath intake": "はっきり聞こえる吸気音",
    "audible intake of breath": "はっきり聞こえる吸気音",
    "abrupt choked gasp": "突然、喉につかえるように息をのむ音",
    "choked gasp": "喉につかえるように息をのむ音",
    "soft inhalation": "静かに息を吸う音",
    "breathy sigh": "息混じりのため息",
    "sharp gasp": "はっと息をのむ音",
    "brief pause": "短い間", "soft breathy chuckle": "息混じりの小さな笑い声",
}
# Modifiers used before an acoustic event. Longest phrases match first.
MOD = {
    "abrupt": "唐突な", "audible": "はっきり聞こえる", "airy": "軽やかな",
    "breathy": "息混じりの", "breathless": "息切れしたような", "brief": "短い",
    "choked": "喉につかえるような", "closed-mouth": "口を閉じたままの",
    "deep": "深い", "drawn-out": "長く引き伸ばした", "faint": "かすかな",
    "forced": "無理に絞り出すような", "gentle": "優しい", "harsh": "荒い",
    "high-pitched": "高い声の", "low-pitched": "低い声の", "low": "低い",
    "long": "長い", "loud": "大きな", "muffled": "こもった", "nasal": "鼻にかかった",
    "prolonged": "長く続く", "quick": "素早い", "quiet": "静かな", "rapid": "速い",
    "sharp": "鋭い", "shaky": "震えるような", "short": "短い", "soft": "小さな",
    "strained": "力んだような", "sudden": "突然の", "tense": "緊張したような",
    "trailing": "次第に消えゆく", "trembling": "震えるような", "wavering": "揺らぐような",
    "wet": "湿った", "weak": "弱々しい", "whispered": "ささやくような",
    "rhythmic": "リズミカルな", "repeated": "繰り返す", "heavy": "重い",
    "slight": "わずかな", "slow": "ゆっくりした", "small": "小さな",
    "high": "高い", "tight": "張りつめた", "strained-sounding": "力んだような",
    "voiced": "声を伴う", "vocalized": "声を伴う", "unvoiced": "声を伴わない",
    "breath": "息の", "guttural": "喉の奥から出る", "raspy": "かすれた",
    "hoarse": "しわがれた", "sustained": "持続する", "stifled": "押し殺した",
    "suppressed": "抑えた", "exaggerated": "誇張した", "relieved": "安堵したような",
    "weary": "疲れた様子の", "tired": "疲れた様子の", "amused": "面白がるような",
    "nervous": "緊張したような", "playful": "おどけたような", "tearful": "涙混じりの",
    "pained": "苦しげな", "surprised": "驚いたような", "hesitant": "ためらうような",
    "flustered": "慌てたような", "slightly": "少し", "very": "とても", "mildly": "やや",
}
EVENTS = {
    "breath intake": "息を吸う音", "intake of breath": "息を吸う音",
    "breath catch": "息が止まるような音", "catch of breath": "息が詰まる音",
    "inhalation": "息を吸う音", "inhale": "息を吸う音", "inhaling": "吸気音",
    "exhalation": "息を吐く音", "exhale": "息を吐く音", "exhaling": "呼気音",
    "breath": "呼吸音", "breaths": "呼吸音", "breathing": "呼吸音",
    "gasp": "息をのむ音", "gasps": "何度か息をのむ音", "gasping": "あえぐような呼吸音",
    "sigh": "ため息", "sighs": "繰り返すため息", "sighing": "ため息",
    "panting": "息を弾ませる音", "pant": "息を弾ませる音", "pants": "息を弾ませる音",
    "chuckle": "くすっと笑う声", "chuckles": "くすくす笑う声", "chuckling": "くすくす笑う声",
    "giggle": "くすくす笑う声", "giggles": "繰り返すくすくす笑い", "giggling": "くすくす笑う声",
    "laugh": "笑い声", "laughs": "笑い声", "laughter": "笑い声", "laughing": "笑い声",
    "grunt": "短いうなり声", "grunts": "繰り返すうなり声", "grunting": "短いうなり声",
    "groan": "うめき声", "groans": "繰り返すうめき声", "groaning": "うめき声",
    "moan": "うめき声", "moans": "繰り返すうめき声", "moaning": "うめき声",
    "whimper": "すすり泣くような声", "whimpers": "すすり泣くような声",
    "whimpering": "すすり泣くような声", "cry": "叫び声", "cries": "繰り返す叫び声",
    "crying": "泣き声", "sob": "すすり泣き", "sobbing": "すすり泣き",
    "hum": "ハミング", "humming": "ハミング", "murmur": "つぶやき",
    "whisper": "ささやき声", "whispering": "ささやき声",
    "pause": "間", "pauses": "間を置く", "silence": "無音の間",
    "mouth sounds": "口の動きの音", "mouth sound": "口の動きの音",
    "lip smack": "唇を鳴らす音", "mouth click": "口を鳴らす音",
    "tongue click": "舌打ち", "swallow": "唾を飲み込む音", "swallowing": "唾を飲み込む音",
    "cough": "咳", "coughing": "咳", "throat clear": "咳払い", "throat clearing": "咳払い",
    "yawn": "あくび", "yawning": "あくび", "sneeze": "くしゃみ",
    "vocalization": "発声", "vocalizations": "繰り返す発声", "voice": "声",
    "sound": "音", "sounds": "音", "tone": "口調", "narrative tone": "語り口",
    "narration": "ナレーション",
}
EVENT_KEYS = sorted(EVENTS, key=lambda s: (-len(s), s))
MOD_KEYS = sorted(MOD, key=lambda s: (-len(s), s))


def phrase(tag: str) -> str | None:
    if tag in EXACT:
        return EXACT[tag]
    if tag in EVENTS:
        return EVENTS[tag]
    # Never guess missing content. Only compose if every part is recognized.
    for separator, connector in ((" and ", "と"), (" followed by ", "、続いて"), (" with ", "を伴う")):
        if separator in tag:
            parts = tag.split(separator)
            translations = [phrase(part) for part in parts]
            if all(translations):
                return connector.join(translations)
    for event in EVENT_KEYS:
        if not tag.endswith(" " + event):
            continue
        prefix = tag[:-len(event)].strip()
        modifiers = []
        while prefix:
            word = next((word for word in MOD_KEYS if prefix == word or prefix.startswith(word + " ")), None)
            if word is None:
                break
            modifiers.append(MOD[word])
            prefix = prefix[len(word):].strip()
        if not prefix and modifiers:
            # Japanese attributive modifiers attach naturally to the sound.
            return "".join(modifiers) + EVENTS[event]
        if prefix in EXACT:
            return EXACT[prefix] + "という調子の" + EVENTS[event]
    return None


def normalize(tag: str, old: str) -> str:
    curated = phrase(tag)
    if curated:
        return curated
    # Conservative fixes to recurring machine-translation errors specific to
    # performance cues, without replacing words in unrelated tags.
    text = old.strip().rstrip("。")
    if re.search(r"\b(?:gasp|gasps|gasping|choked)\b", tag):
        text = text.replace("呼吸困難", "息をのむ音").replace("息を吸い込む行為", "息をのむ音")
    if re.search(r"\b(?:inhale|inhalation|intake)\b", tag):
        text = text.replace("呼吸摂取", "吸気音").replace("呼吸摂取量", "吸気音").replace("吸入", "吸気")
    if re.search(r"\bmeasured\b", tag):
        text = text.replace("測定された", "落ち着いた調子の").replace("測定", "落ち着いた調子の")
    if "cutoff" in tag or "cut off" in tag:
        text = text.replace("切断", "声の途切れ")
    if "soft" in tag:
        text = text.replace("ソフトな", "柔らかな").replace("ソフト", "柔らかな")
    if "strained" in tag:
        text = text.replace("緊張状態にあります", "力んだ様子").replace("緊張状態", "力んだ様子")
    text = re.sub(r"([ぁ-んァ-ヶ一-龯]{1,10})\s*（\s*\1\s*）", r"\1", text)
    # Remove redundant repeated original tag in machine bilingual output.
    if text.lower().startswith(tag.lower() + "（") and text.endswith("）"):
        text = text[len(tag)+1:-1]
    return text.strip() or old


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    official = json.loads((args.root / "studio_backend/irodori_tags.json").read_text(encoding="utf-8"))
    path = args.root / "studio_backend/irodori_tags_ja.json"
    old = json.loads(path.read_text(encoding="utf-8"))
    assert set(old) == {tag for tag, _ in official} and len(old) == 17425
    new = {tag: normalize(tag, old[tag]) for tag, _ in official}
    assert all(isinstance(v, str) and v.strip() for v in new.values())
    print("entries", len(new), "changed", sum(old[k] != v for k, v in new.items()),
          "curated/composed", sum(phrase(k) is not None for k in new))
    path.write_text(json.dumps(new, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
