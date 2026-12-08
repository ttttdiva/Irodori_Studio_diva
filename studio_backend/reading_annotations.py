from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Public value objects.  The detector returns JSON-compatible dictionaries,
# but these classes are useful to callers that prefer a typed representation.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AnnotationCandidate:
    reading: str
    label: str | None = None

    def to_dict(self) -> dict[str, str]:
        result = {"reading": self.reading}
        if self.label:
            result["label"] = self.label
        return result


@dataclass(frozen=True)
class Annotation:
    kind: str
    start: int
    end: int
    surface: str
    candidates: tuple[AnnotationCandidate, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "start": self.start,
            "end": self.end,
            "surface": self.surface,
            "candidates": [candidate.to_dict() for candidate in self.candidates],
        }


# A deliberately small, authored seed.  This is not a copy of NDL/UniDic;
# users can provide additional entries through ``extra_homographs`` or the
# ``reading_dict`` argument.  Keeping this list short also avoids marking
# every ordinary kanji word in a script as ambiguous.
_HETERONYM_SEED: dict[str, tuple[str, ...]] = {
    "今日": ("きょう", "こんにち"),
    "明日": ("あした", "あす", "みょうにち"),
    "昨日": ("きのう", "さくじつ"),
    "行方": ("ゆくえ", "なめかた"),
    "人気": ("にんき", "ひとけ"),
    "生物": ("せいぶつ", "なまもの"),
    "市場": ("いちば", "しじょう"),
    "上手": ("じょうず", "うわて"),
    "下手": ("へた", "しもて"),
    "一日": ("いちにち", "ついたち"),
    "二人": ("ふたり", "ににん"),
    "日本": ("にほん", "にっぽん"),
    "開く": ("ひらく", "あく"),
    "入る": ("はいる", "いる"),
    "行く": ("いく", "ゆく"),
    "言う": ("いう", "ゆう"),
    "辛い": ("からい", "つらい"),
    "空く": ("あく", "すく"),
    "空": ("そら", "から"),
    "角": ("かど", "かく"),
    "通": ("とおり", "つう"),
}

_DIGIT_HIRAGANA = {
    "0": "ぜろ",
    "1": "いち",
    "2": "に",
    "3": "さん",
    "4": "よん",
    "5": "ご",
    "6": "ろく",
    "7": "なな",
    "8": "はち",
    "9": "きゅう",
}

_KANJI_DIGITS = "〇一二三四五六七八九"
_KANJI_BY_DIGIT = dict(enumerate(_KANJI_DIGITS))

# Common irregular counters.  Unknown numbers intentionally fall back to a
# transparent ``number + counter`` reading instead of importing a large
# external lexicon.
_COUNTER_BASE = {
    "本": "ほん",
    "匹": "ひき",
    "個": "こ",
    "人": "にん",
    "杯": "はい",
    "枚": "まい",
    "冊": "さつ",
    "台": "だい",
    "階": "かい",
    "歳": "さい",
    "分": "ふん",
    "秒": "びょう",
    "年": "ねん",
    "月": "かげつ",
    "日": "にち",
    "回": "かい",
    "度": "ど",
    "倍": "ばい",
    "件": "けん",
    "軒": "けん",
    "名": "めい",
    "着": "ちゃく",
    "羽": "わ",
    "足": "そく",
    "組": "くみ",
    "箱": "はこ",
}

_COUNTER_IRREGULAR: dict[tuple[str, int], str] = {
    # 人
    ("人", 1): "ひとり",
    ("人", 2): "ふたり",
    ("人", 4): "よにん",
    ("人", 7): "ななにん",
    ("人", 9): "きゅうにん",
    # 本
    ("本", 1): "いっぽん",
    ("本", 3): "さんぼん",
    ("本", 6): "ろっぽん",
    ("本", 8): "はっぽん",
    ("本", 10): "じゅっぽん",
    # 匹
    ("匹", 1): "いっぴき",
    ("匹", 3): "さんびき",
    ("匹", 6): "ろっぴき",
    ("匹", 8): "はっぴき",
    ("匹", 10): "じゅっぴき",
    # 個 / 杯 / 分 / 歳
    ("個", 1): "いっこ",
    ("個", 6): "ろっこ",
    ("個", 8): "はっこ",
    ("個", 10): "じゅっこ",
    ("杯", 1): "いっぱい",
    ("杯", 3): "さんばい",
    ("杯", 6): "ろっぱい",
    ("杯", 8): "はっぱい",
    ("杯", 10): "じゅっぱい",
    ("分", 1): "いっぷん",
    ("分", 3): "さんぷん",
    ("分", 4): "よんぷん",
    ("分", 6): "ろっぷん",
    ("分", 8): "はっぷん",
    ("分", 10): "じゅっぷん",
    ("歳", 1): "いっさい",
    ("歳", 8): "はっさい",
    ("歳", 10): "じゅっさい",
    ("日", 1): "ついたち",
    ("日", 2): "ふつか",
    ("日", 3): "みっか",
    ("日", 4): "よっか",
    ("日", 5): "いつか",
    ("日", 6): "むいか",
    ("日", 7): "なのか",
    ("日", 8): "ようか",
    ("日", 9): "ここのか",
    ("日", 10): "とおか",
    ("日", 14): "じゅうよっか",
    ("日", 20): "はつか",
    ("日", 24): "にじゅうよっか",
}

_UNIT_READINGS = {
    "%": "ぱーせんと",
    "％": "ぱーせんと",
    "km": "きろめーとる",
    "kg": "きろぐらむ",
    "cm": "せんちめーとる",
    "mm": "みりめーとる",
    "m": "めーとる",
    "g": "ぐらむ",
    "円": "えん",
}

# More specific forms are tried first.  The detector's occupancy mask and the
# final overlap pass provide a second line of defence for mixed notation.
_RE_VERSION = re.compile(r"(?i)(?<![0-9０-９A-Za-z])v[0-9０-９]+(?:[.．][0-9０-９]+)+(?![0-9０-９A-Za-z])")
_RE_DATE = re.compile(
    r"(?<![0-9０-９])"
    r"[0-9０-９]{4}(?:[/／\-−][0-9０-９]{1,2}(?:[/／\-−][0-9０-９]{1,2})日?|年[0-9０-９]{1,2}月[0-9０-９]{1,2}日?)"
    r"(?![0-9０-９])"
)
_RE_TIME_JP = re.compile(
    r"(?<![0-9０-９])[0-9０-９]{1,2}時(?:[0-9０-９]{1,2}分)?(?:[0-9０-９]{1,2}秒)?(?![0-9０-９])"
)
_RE_TIME = re.compile(
    r"(?<![0-9０-９])[0-9０-９]{1,2}[:：][0-9０-９]{2}(?:[:：][0-9０-９]{2})?(?![0-9０-９])"
)
_RE_RANGE = re.compile(
    r"(?<![0-9０-９])[0-9０-９]+[〜~\-−][0-9０-９]+"
    r"(?:本|匹|個|人|杯|枚|冊|台|階|歳|分|秒|年|月|日)?"
    r"(?![0-9０-９])"
)
_RE_FRACTION = re.compile(
    r"(?<![0-9０-９])[0-9０-９]{1,4}[/／][0-9０-９]{1,4}(?![0-9０-９])"
)
_RE_ORDINAL = re.compile(
    r"(?<![0-9０-９])(?:第[0-9０-９]+|[0-9０-９]+番目|[0-9０-９]+位)(?![0-9０-９])"
)
_RE_COUNTER = re.compile(
    r"(?<![0-9０-９])[0-9０-９]+(?:[.．][0-9０-９]+)?"
    r"(?:本|匹|個|人|杯|枚|冊|台|階|歳|分|秒|年|月|日|回|度|倍|件|軒|名|着|羽|足|組|箱)"
    r"(?![0-9０-９])"
)
_RE_UNIT = re.compile(
    r"(?<![0-9０-９])[0-9０-９]+(?:[.．][0-9０-９]+)?"
    r"(?:%|％|km|kg|cm|mm|m|g|円)(?![A-Za-z])"
)
_RE_DECIMAL = re.compile(r"(?<![0-9０-９])[0-9０-９]+[.．][0-9０-９]+(?![0-9０-９])")
_RE_INTEGER = re.compile(r"(?<![0-9０-９])[0-9０-９]+(?![0-9０-９])")


def katakana_to_hiragana(value: str) -> str:
    """Convert standard katakana (including ヵ/ヶ) to hiragana.

    Prolonged sound marks and punctuation are deliberately left untouched.
    """

    return "".join(
        chr(ord(ch) - 0x60) if 0x30A1 <= ord(ch) <= 0x30F6 else ch
        for ch in str(value)
    )


def _normalize_digits(value: str) -> str:
    return str(value).translate(str.maketrans("０１２３４５６７８９", "0123456789"))


def _normalize_surface(value: str) -> str:
    # NFKC is intentionally not applied to candidates: it would alter user
    # readings.  For parsing, digits and full-width slash/colon are enough.
    return _normalize_digits(value).replace("／", "/").replace("：", ":").replace("．", ".")


def _as_reading_list(raw: Any) -> list[tuple[str, str | None]]:
    """Coerce common dictionary forms into ``(reading, label)`` pairs."""

    if raw is None:
        return []
    if isinstance(raw, Mapping):
        if "reading" in raw:
            return _as_reading_list(raw.get("reading"))
        if "readings" in raw:
            return _as_reading_list(raw.get("readings"))
        return []
    if isinstance(raw, str):
        return [(part.strip(), None) for part in re.split(r"[/／,、]", raw) if part.strip()]
    if isinstance(raw, Sequence) and not isinstance(raw, (bytes, bytearray)):
        result: list[tuple[str, str | None]] = []
        for item in raw:
            if isinstance(item, Mapping):
                reading = str(item.get("reading") or item.get("value") or "").strip()
                label = str(item.get("label") or "").strip() or None
                if reading:
                    result.append((reading, label))
            elif item is not None:
                reading = str(item).strip()
                if reading:
                    result.append((reading, None))
        return result
    text = str(raw).strip()
    return [(text, None)] if text else []


def _coerce_entries(value: Any, default_kind: str) -> list[dict[str, Any]]:
    """Accept list, mapping, or shorthand strings used by older clients."""

    if value is None:
        return []
    if isinstance(value, Mapping):
        # A single entry has an explicit surface.  Otherwise treat keys as a
        # compact ``surface -> readings`` dictionary.
        if value.get("surface") is not None:
            return [dict(value)]
        entries: list[dict[str, Any]] = []
        for surface, raw in value.items():
            if surface in {"kind", "reading", "readings", "label", "note"}:
                continue
            entries.append({"surface": str(surface), "readings": raw, "kind": default_kind})
        return entries
    if isinstance(value, str):
        return [{"surface": value, "kind": default_kind}]
    if isinstance(value, Sequence):
        result = []
        for item in value:
            if isinstance(item, Mapping):
                result.append(dict(item))
            elif item is not None:
                result.append({"surface": str(item), "kind": default_kind})
        return result
    return []


def _entry_candidates(entry: Mapping[str, Any], *, heteronym: bool = False) -> list[dict[str, str]]:
    raw = entry.get("readings")
    if raw is None:
        raw = entry.get("reading")
    if raw is None:
        raw = entry.get("candidates")
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for reading, label in _as_reading_list(raw):
        reading = reading.strip()
        if heteronym:
            reading = katakana_to_hiragana(reading)
        if not reading or reading in seen:
            continue
        seen.add(reading)
        item: dict[str, str] = {"reading": reading}
        if label:
            item["label"] = label
        result.append(item)
    return result


def _merge_candidates(
    existing: Iterable[Mapping[str, Any]],
    additions: Iterable[Mapping[str, Any]],
    *,
    heteronym: bool = False,
) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for candidate in [*existing, *additions]:
        if not isinstance(candidate, Mapping):
            continue
        reading = str(candidate.get("reading") or candidate.get("value") or "").strip()
        if heteronym:
            reading = katakana_to_hiragana(reading)
        if not reading or reading in seen:
            continue
        seen.add(reading)
        item = {"reading": reading}
        label = str(candidate.get("label") or "").strip()
        if label:
            item["label"] = label
        result.append(item)
    return result


def _number_hiragana(number: int) -> str:
    if number == 0:
        return "ぜろ"
    if number < 0:
        return "まいなす" + _number_hiragana(-number)
    if number < 10:
        return _DIGIT_HIRAGANA[str(number)]
    if number < 100:
        tens, ones = divmod(number, 10)
        head = "じゅう" if tens == 1 else _DIGIT_HIRAGANA[str(tens)] + "じゅう"
        return head + (_DIGIT_HIRAGANA[str(ones)] if ones else "")
    if number < 1000:
        hundreds, rest = divmod(number, 100)
        head = {1: "ひゃく", 3: "さんびゃく", 6: "ろっぴゃく", 8: "はっぴゃく"}.get(
            hundreds, _DIGIT_HIRAGANA[str(hundreds)] + "ひゃく"
        )
        return head + (_number_hiragana(rest) if rest else "")
    if number < 10000:
        thousands, rest = divmod(number, 1000)
        head = {1: "せん", 3: "さんぜん", 8: "はっせん"}.get(
            thousands, _DIGIT_HIRAGANA[str(thousands)] + "せん"
        )
        return head + (_number_hiragana(rest) if rest else "")
    # Keep long identifiers legible and deterministic.
    return "".join(_DIGIT_HIRAGANA[d] for d in str(number))


def _number_katakana(number: int) -> str:
    return _hiragana_to_katakana(_number_hiragana(number))


def _hiragana_to_katakana(value: str) -> str:
    return "".join(chr(ord(ch) + 0x60) if 0x3041 <= ord(ch) <= 0x3096 else ch for ch in value)


def _number_kanji(number: int) -> str:
    if number < 10:
        return _KANJI_BY_DIGIT[number]
    if number < 100:
        tens, ones = divmod(number, 10)
        result = "" if tens == 1 else _KANJI_BY_DIGIT[tens]
        result += "十"
        return result + (_KANJI_BY_DIGIT[ones] if ones else "")
    if number < 1000:
        hundreds, rest = divmod(number, 100)
        result = "" if hundreds == 1 else _KANJI_BY_DIGIT[hundreds]
        result += "百"
        return result + (_number_kanji(rest) if rest else "")
    if number < 10000:
        thousands, rest = divmod(number, 1000)
        result = "" if thousands == 1 else _KANJI_BY_DIGIT[thousands]
        result += "千"
        return result + (_number_kanji(rest) if rest else "")
    return str(number)


def _parse_number(value: str) -> int | None:
    normalized = _normalize_surface(value)
    if not normalized.isdigit():
        return None
    try:
        return int(normalized)
    except ValueError:
        return None


def _counter_candidates(number_raw: str, counter: str) -> list[dict[str, str]]:
    number = _parse_number(number_raw)
    if number is None:
        return []
    reading = _COUNTER_IRREGULAR.get((counter, number))
    if reading is None:
        reading = _number_hiragana(number) + _COUNTER_BASE.get(counter, counter)
    katakana = _hiragana_to_katakana(reading)
    return _merge_candidates(
        [],
        [
            {"reading": reading, "label": "ひらがな"},
            {"reading": katakana, "label": "カタカナ"},
        ],
    )


_DAY_READINGS = {
    1: "ついたち", 2: "ふつか", 3: "みっか", 4: "よっか", 5: "いつか",
    6: "むいか", 7: "なのか", 8: "ようか", 9: "ここのか", 10: "とおか",
    11: "じゅういちにち", 12: "じゅうににち", 13: "じゅうさんにち", 14: "じゅうよっか",
    15: "じゅうごにち", 16: "じゅうろくにち", 17: "じゅうしちにち", 18: "じゅうはちにち",
    19: "じゅうくにち", 20: "はつか", 21: "にじゅういちにち", 22: "にじゅうににち",
    23: "にじゅうさんにち", 24: "にじゅうよっか", 25: "にじゅうごにち", 26: "にじゅうろくにち",
    27: "にじゅうしちにち", 28: "にじゅうはちにち", 29: "にじゅうくにち", 30: "さんじゅうにち",
    31: "さんじゅういちにち",
}
_MONTH_READINGS = {
    1: "いちがつ", 2: "にがつ", 3: "さんがつ", 4: "しがつ", 5: "ごがつ", 6: "ろくがつ",
    7: "しちがつ", 8: "はちがつ", 9: "くがつ", 10: "じゅうがつ", 11: "じゅういちがつ", 12: "じゅうにがつ",
}


def _date_candidates(surface: str) -> list[dict[str, str]]:
    normalized = _normalize_surface(surface)
    m = re.fullmatch(r"(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})日?", normalized)
    if m is None:
        m = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日?", normalized)
    if m is None:
        return []
    year, month, day = map(int, m.groups())
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return []
    year_hira = _number_hiragana(year)
    month_hira = _MONTH_READINGS.get(month, _number_hiragana(month) + "がつ")
    day_hira = _DAY_READINGS.get(day, _number_hiragana(day) + "にち")
    notation = f"{year}年{month}月{day}日"
    candidates: list[dict[str, str]] = []
    if notation != surface:
        candidates.append({"reading": notation, "label": "日付"})
    candidates.append({"reading": f"{year_hira}ねん{month_hira}{day_hira}", "label": "日付読み"})
    return _merge_candidates([], candidates)


def _parse_hms(surface: str) -> tuple[int, int, int] | None:
    normalized = _normalize_surface(surface)
    if ":" in normalized:
        parts = normalized.split(":")
        if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts):
            return None
        h, minute = int(parts[0]), int(parts[1])
        second = int(parts[2]) if len(parts) == 3 else 0
    else:
        m = re.fullmatch(r"(\d{1,2})時(?:(\d{1,2})分)?(?:(\d{1,2})秒)?", normalized)
        if m is None:
            return None
        h, minute, second = int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0)
    if not (0 <= h <= 24 and 0 <= minute <= 59 and 0 <= second <= 59):
        return None
    return h, minute, second


def _minute_hiragana(value: int) -> str:
    if value == 0:
        return ""
    irregular = {1: "いっぷん", 3: "さんぷん", 4: "よんぷん", 6: "ろっぷん", 8: "はっぷん", 10: "じゅっぷん"}
    if value in irregular:
        return irregular[value]
    base = _number_hiragana(value)
    # Japanese minute assimilation is most noticeable for round tens; for
    # compound values a transparent ``...ふん`` remains understandable.
    if value % 10 == 0:
        return base + "ぷん"
    return base + "ふん"


def _time_candidates(surface: str) -> list[dict[str, str]]:
    parsed = _parse_hms(surface)
    if parsed is None:
        return []
    hour, minute, second = parsed
    hour_word = {4: "よじ", 7: "しちじ", 9: "くじ"}.get(hour, _number_hiragana(hour) + "じ")
    reading = hour_word + _minute_hiragana(minute)
    if second:
        reading += _number_hiragana(second) + "びょう"
    notation = f"{hour}時{minute}分" + (f"{second}秒" if second else "")
    candidates: list[dict[str, str]] = []
    if notation != surface:
        candidates.append({"reading": notation, "label": "時刻"})
    candidates.append({"reading": reading, "label": "時刻読み"})
    return _merge_candidates([], candidates)


def _fraction_candidates(surface: str) -> list[dict[str, str]]:
    normalized = _normalize_surface(surface)
    if "/" not in normalized:
        return []
    left, right = normalized.split("/", 1)
    if not (left.isdigit() and right.isdigit()):
        return []
    numerator, denominator = int(left), int(right)
    result: list[dict[str, str]] = []
    if 1 <= numerator <= 12 and 1 <= denominator <= 31:
        result.append({"reading": f"{numerator}月{denominator}日", "label": "日付"})
        result.append(
            {
                "reading": _MONTH_READINGS.get(numerator, _number_hiragana(numerator) + "がつ")
                + _DAY_READINGS.get(denominator, _number_hiragana(denominator) + "にち"),
                "label": "日付読み",
            }
        )
    # Slash notation is intentionally ambiguous; always provide fraction.
    result.append({"reading": f"{denominator}分の{numerator}", "label": "分数"})
    result.append({"reading": f"{_number_hiragana(denominator)}ぶんの{_number_hiragana(numerator)}", "label": "分数読み"})
    if 0 <= numerator <= 24 and 0 <= denominator <= 59:
        result.extend(
            [
                {"reading": f"{numerator}時{denominator}分", "label": "時刻"},
                {"reading": _time_candidates(f"{numerator}:{denominator:02d}")[1]["reading"], "label": "時刻読み"},
            ]
        )
    return _merge_candidates([], result)


def _version_candidates(surface: str) -> list[dict[str, str]]:
    normalized = _normalize_surface(surface)
    digits = normalized[1:] if normalized.lower().startswith("v") else normalized
    return [{"reading": "バージョン" + digits.replace(".", "てん"), "label": "バージョン"}]


def _ordinal_candidates(surface: str) -> list[dict[str, str]]:
    normalized = _normalize_surface(surface)
    if normalized.startswith("第"):
        number = normalized[1:]
        return [
            {"reading": "だい" + number, "label": "序数"},
            {"reading": number + "ばんめ", "label": "番目"},
        ]
    if normalized.endswith("番目"):
        number = normalized[:-2]
        return [
            {"reading": "だい" + number, "label": "序数"},
            {"reading": number + "ばんめ", "label": "番目"},
        ]
    if normalized.endswith("位"):
        number = normalized[:-1]
        return [{"reading": number + "い", "label": "順位"}]
    return []


def _numeric_candidates(surface: str, kind: str) -> list[dict[str, str]]:
    normalized = _normalize_surface(surface)
    if kind == "date":
        return _date_candidates(surface)
    if kind in {"time", "time_jp"}:
        return _time_candidates(surface)
    if kind == "fraction":
        return _fraction_candidates(surface)
    if kind == "version":
        return _version_candidates(surface)
    if kind == "ordinal":
        return _ordinal_candidates(surface)
    if kind == "counter":
        m = re.fullmatch(r"([0-9]+)(?:\.([0-9]+))?(.+)", normalized)
        if m is None:
            return []
        number_raw = m.group(1) + ("." + m.group(2) if m.group(2) else "")
        if "." in number_raw:
            return [{"reading": _number_hiragana(int(float(number_raw))) + m.group(3), "label": "ひらがな"}]
        return _counter_candidates(number_raw, m.group(3))
    if kind == "unit":
        m = re.fullmatch(r"([0-9]+)(?:\.([0-9]+))?(.+)", normalized)
        if m is None:
            return []
        number = m.group(1) + ("." + m.group(2) if m.group(2) else "")
        unit = m.group(3)
        if "." in number:
            numeric = "てん".join(_number_hiragana(int(part)) for part in number.split("."))
        else:
            numeric = _number_hiragana(int(number))
        unit_reading = _UNIT_READINGS.get(unit, unit)
        return [
            {"reading": numeric + unit_reading, "label": "ひらがな"},
                {"reading": _hiragana_to_katakana(numeric) + _hiragana_to_katakana(unit_reading), "label": "カタカナ"},
        ]
    if kind == "range":
        return [{"reading": surface, "label": "範囲"}]
    if kind == "decimal":
        if "." not in normalized:
            return []
        whole, fraction = normalized.split(".", 1)
        if not (whole.isdigit() and fraction.isdigit()):
            return []
        whole_hira = _number_hiragana(int(whole))
        fraction_hira = "".join(_DIGIT_HIRAGANA[d] for d in fraction)
        hira = f"{whole_hira}てん{fraction_hira}"
        return _merge_candidates(
            [],
            [
                {"reading": hira, "label": "小数"},
                {"reading": _hiragana_to_katakana(whole_hira) + "テン" + _hiragana_to_katakana(fraction_hira), "label": "小数カタカナ"},
            ],
        )
    number = _parse_number(normalized)
    if number is None:
        return []
    candidates = [
        {"reading": _number_hiragana(number), "label": "数"},
        {"reading": _hiragana_to_katakana(_number_hiragana(number)), "label": "カタカナ"},
        {"reading": _number_kanji(number), "label": "漢数字"},
    ]
    if len(normalized) >= 2:
        hira_digits = "".join(_DIGIT_HIRAGANA[d] for d in normalized)
        candidates.extend(
            [
                {"reading": hira_digits, "label": "桁読み"},
                {"reading": _hiragana_to_katakana(hira_digits), "label": "桁読みカタカナ"},
            ]
        )
    return _merge_candidates([], candidates)


def _make_annotation(kind: str, start: int, end: int, surface: str, candidates: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "kind": kind,
        "start": int(start),
        "end": int(end),
        "surface": surface,
        "candidates": _merge_candidates([], candidates, heteronym=kind == "heteronym"),
    }


def _find_numeric_annotations(text: str) -> list[dict[str, Any]]:
    patterns: tuple[tuple[str, re.Pattern[str]], ...] = (
        ("version", _RE_VERSION),
        ("date", _RE_DATE),
        ("time_jp", _RE_TIME_JP),
        ("time", _RE_TIME),
        ("fraction", _RE_FRACTION),
        ("ordinal", _RE_ORDINAL),
        ("range", _RE_RANGE),
        ("counter", _RE_COUNTER),
        ("unit", _RE_UNIT),
        ("decimal", _RE_DECIMAL),
        ("integer", _RE_INTEGER),
    )
    occupied = [False] * len(text)
    result: list[dict[str, Any]] = []
    for kind, pattern in patterns:
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(occupied[start:end]):
                continue
            surface = match.group(0)
            candidates = _numeric_candidates(surface, kind)
            if not candidates:
                continue
            for index in range(start, end):
                occupied[index] = True
            # The public kind is intentionally stable: numeric subtype is
            # conveyed by candidate labels rather than leaking parser details.
            result.append(_make_annotation("numeric", start, end, surface, candidates))
    return result


def _reading_entries(
    extra_homographs: Any,
    reading_dict: Any,
) -> tuple[dict[str, list[dict[str, str]]], dict[str, list[dict[str, str]]], dict[str, list[dict[str, str]]]]:
    heteronyms: dict[str, list[dict[str, str]]] = {}
    numerics: dict[str, list[dict[str, str]]] = {}
    english: dict[str, list[dict[str, str]]] = {}

    for entry in _coerce_entries(extra_homographs, "heteronym"):
        surface = str(entry.get("surface") or "").strip()
        if not surface:
            continue
        candidates = _entry_candidates(entry, heteronym=True)
        if not candidates and surface in _HETERONYM_SEED:
            candidates = [{"reading": reading} for reading in _HETERONYM_SEED[surface]]
        heteronyms[surface] = _merge_candidates(heteronyms.get(surface, []), candidates, heteronym=True)

    for entry in _coerce_entries(reading_dict, "heteronym"):
        surface = str(entry.get("surface") or "").strip()
        if not surface:
            continue
        kind = str(entry.get("kind") or "heteronym").strip().lower()
        candidates = _entry_candidates(entry, heteronym=kind == "heteronym")
        target = heteronyms if kind == "heteronym" else numerics if kind == "numeric" else english if kind == "english" else None
        if target is None:
            continue
        target[surface] = _merge_candidates(target.get(surface, []), candidates, heteronym=kind == "heteronym")

    return heteronyms, numerics, english


def _find_dictionary_hits(
    text: str,
    kind: str,
    lookup: Mapping[str, list[dict[str, str]]],
    existing: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    for surface, candidates in sorted(lookup.items(), key=lambda pair: (-len(pair[0]), pair[0])):
        if not surface:
            continue
        offset = 0
        while True:
            start = text.find(surface, offset)
            if start < 0:
                break
            end = start + len(surface)
            # Merge an exact automatic hit instead of producing a duplicate.
            exact = next((a for a in existing if a["kind"] == kind and a["start"] == start and a["end"] == end), None)
            if exact is not None:
                exact["candidates"] = _merge_candidates(exact.get("candidates", []), candidates, heteronym=kind == "heteronym")
            elif not any(a["start"] < end and start < a["end"] for a in existing):
                existing.append(_make_annotation(kind, start, end, surface, candidates))
            offset = start + 1
    return existing


def _resolve_overlaps(annotations: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    # Longest match wins; for equal spans an earlier insertion wins.  This
    # protects dates/fractions/counters from their nested integer matches and
    # prevents a user dictionary from producing overlapping marks.
    indexed = list(enumerate(annotations))
    indexed.sort(
        key=lambda pair: (
            int(pair[1].get("start", -1)),
            -(int(pair[1].get("end", -1)) - int(pair[1].get("start", -1))),
            pair[0],
        )
    )
    kept: list[dict[str, Any]] = []
    for _index, raw in indexed:
        try:
            start, end = int(raw["start"]), int(raw["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if start < 0 or end <= start:
            continue
        if any(item["start"] < end and start < item["end"] for item in kept):
            continue
        kept.append({
            "kind": str(raw.get("kind") or ""),
            "start": start,
            "end": end,
            "surface": str(raw.get("surface") or ""),
            "candidates": _merge_candidates([], raw.get("candidates") or [], heteronym=str(raw.get("kind")) == "heteronym"),
        })
    kept.sort(key=lambda item: (item["start"], item["end"], item["kind"]))
    return kept


def detect_annotations(
    text: str,
    extra_homographs: Any = None,
    reading_dict: Any = None,
) -> list[dict[str, Any]]:
    """Detect numeric and Japanese heteronym reading suggestions.

    ``start``/``end`` use Python Unicode code-point offsets, matching the
    frontend's ``[...text]`` indexing even when an emoji precedes a hit.  The
    detector intentionally has no automatic English/alkana dependency; only
    explicitly supplied ``kind=\"english\"`` dictionary entries are returned.
    """

    source = str(text or "")
    if not source:
        return []
    heteronyms, numerics, english = _reading_entries(extra_homographs, reading_dict)
    result = _find_numeric_annotations(source)

    # Seed and explicit heteronym entries are matched longest-first.  The seed
    # entries are only used when they have at least one useful candidate.
    heteronym_lookup = {surface: [{"reading": r} for r in readings] for surface, readings in _HETERONYM_SEED.items()}
    for surface, candidates in heteronyms.items():
        heteronym_lookup[surface] = _merge_candidates(heteronym_lookup.get(surface, []), candidates, heteronym=True)
    _find_dictionary_hits(source, "heteronym", heteronym_lookup, result)

    # Numeric and English entries in a user dictionary are opt-in; there is no
    # external English detector, satisfying local/offline deployments.
    _find_dictionary_hits(source, "numeric", numerics, result)
    _find_dictionary_hits(source, "english", english, result)
    return _resolve_overlaps(result)


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _validated_readings(text: str, readings: Any) -> list[dict[str, Any]]:
    if readings is None:
        return []
    if isinstance(readings, Mapping):
        readings = [readings]
    try:
        entries = list(readings)
    except TypeError:
        return []
    validated: list[dict[str, Any]] = []
    for order, raw in enumerate(entries):
        if raw is None:
            continue
        try:
            start = int(_field(raw, "start"))
            end = int(_field(raw, "end"))
        except (TypeError, ValueError):
            continue
        surface = _field(raw, "surface")
        reading = _field(raw, "reading")
        if reading is None:
            reading = _field(raw, "selectedReading")
        if reading is None:
            reading = _field(raw, "value")
        kind = str(_field(raw, "kind", "") or "")
        if not isinstance(surface, str) or not isinstance(reading, str):
            continue
        if start < 0 or end <= start or end > len(text):
            continue
        if text[start:end] != surface or not reading.strip():
            continue
        normalized = katakana_to_hiragana(reading.strip()) if kind == "heteronym" else reading.strip()
        validated.append({"start": start, "end": end, "surface": surface, "reading": normalized, "kind": kind, "order": order})

    # Keep one non-overlapping span.  Source position, then end offset, then
    # persisted order gives deterministic first-wins semantics for overlapping
    # UI edits (the same rule used by the browser helper).
    validated.sort(key=lambda item: (item["start"], item["end"], item["order"]))
    kept: list[dict[str, Any]] = []
    for entry in validated:
        if any(item["start"] < entry["end"] and entry["start"] < item["end"] for item in kept):
            continue
        kept.append(entry)
    return kept


def apply_readings(text: str, readings: Any) -> str:
    """Apply validated readings for synthesis while leaving display text intact.

    Offsets are validated against the original string, stale entries are
    discarded, and replacements are performed from the end backwards so each
    stored span remains valid after an earlier replacement changes length.
    """

    source = str(text or "")
    valid = _validated_readings(source, readings)
    for entry in sorted(valid, key=lambda item: (item["start"], item["end"]), reverse=True):
        source = source[: entry["start"]] + entry["reading"] + source[entry["end"] :]
    return source


__all__ = [
    "Annotation",
    "AnnotationCandidate",
    "apply_readings",
    "detect_annotations",
    "katakana_to_hiragana",
]
