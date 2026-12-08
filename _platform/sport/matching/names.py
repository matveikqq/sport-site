"""Сходство названий команд: русское (Winline) против английского (ESPN)."""
import difflib, re, unicodedata

TR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
              ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "h", "ts", "ch", "sh",
               "sch", "", "y", "", "e", "yu", "ya"]))
EN_DROP = {"fc", "sk", "fk", "cf", "sc", "ac", "if", "ff", "bk", "hb", "oh", "ol", "afc", "cd", "ud", "as", "ss", "sv", "vfb", "vfl", "tsg", "women", "ladies", "w"}
RU_DROP = {"фк", "ск", "квиннер"}
PHON = (("tsch", "#"), ("sch", "sh"), ("ch", "#"), ("ck", "k"), ("ph", "f"), ("th", "t"), ("ee", "i"), ("oo", "u"), ("ou", "u"), ("w", "v"),
        ("x", "ks"), ("q", "k"), ("ce", "se"), ("ci", "si"), ("cy", "si"), ("c", "k"), ("j", "y"), ("ie", "i"), ("ei", "ay"), ("zh", "j"), ("#", "ch"))

TOKEN_FLOOR, STRONG_CAP = 0.65, 0.69

def split_tags(name, ru):
    """(набор меток, название без меток). Метки: U21 и т. п., B (дубль). Женская метка отбрасывается: ESPN ее не ставит."""
    s = " " + (name or "").strip() + " "; tags = set()
    s = re.sub(r"\(ж\)|\(жен\)", " ", s, flags=re.I)
    m = re.search(r"\bU-?(\d\d)\b", s, re.I) or (re.search(r"\(?до\s?(\d\d)\)?", s, re.I) if ru else None)
    if m: tags.add("U" + m.group(1)); s = s.replace(m.group(0), " ")
    if re.search(r"\(мол\)|\(рез\)", s, re.I): tags.add("B"); s = re.sub(r"\(мол\)|\(рез\)", " ", s, flags=re.I)
    m = re.search(r"\s(II|2|Б|B)\s*$" if ru else r"\s(II|2|B)\s*$", s)
    if m: tags.add("B"); s = s[:m.start()] + " "
    m = re.search(r"-2\s*$", s)
    if m: tags.add("B"); s = s[:m.start()] + " "
    return tags, " ".join(s.split())

def _phon(s):
    s = re.sub(r"[^a-z ]", " ", s)
    for a, b in PHON: s = s.replace(a, b)
    return re.sub(r"(.)\1", r"\1", s)

def key_ru(name):
    """Ключ словаря: название без меток, строчными."""
    return split_tags(name, True)[1].lower().replace("ё", "е")

def _tok_ru(base):
    s = re.sub(r"у(?=[эоиа])", "в", base.lower().replace("ё", "е"))   # Уэнсдей, Уотфорд: английская w
    return [_phon("".join(TR.get(c, c) for c in t)) for t in s.split() if t not in RU_DROP]

def _tok_en(base, spanish=False):
    """spanish=True: j и g перед e/i читаются как «х» (Badajoz → Бадахос, Getafe → Хетафе)."""
    s = base.lower().replace("ø", "o").replace("ß", "ss").replace("æ", "ae").replace("ł", "l").replace("đ", "d")
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    if spanish: s = re.sub(r"g(?=[ei])", "h", s.replace("j", "h"))
    s = re.sub(r"(l|n|r|s)ey\b", r"\1i", s).replace("wednes", "wens").replace("ay", "ey")
    return [_phon(t) for t in re.sub(r"[^a-z0-9 ]", " ", s).split() if t not in EN_DROP]

def similar(ru, en, aliases):
    """0..1. 1.0 при совпадении по словарю. 0, если метки (дубль, возраст) не совпали."""
    if not ru or not en: return 0
    tr, br = split_tags(ru, True); te, be = split_tags(en, False)
    if tr != te or not br or not be: return 0
    if be.lower() in [x.lower() for x in aliases.get(br.lower().replace("ё", "е"), [])]: return 1.0
    a = [t for t in _tok_ru(br) if t.strip()]
    if not a: return 0
    # ESPN не говорит, на каком языке название, поэтому пробуем обычное чтение и испанское, берем лучшее
    return max(_score(a, [t for t in _tok_en(be, sp) if t.strip()]) for sp in (False, True))

def _score(a, b):
    if not b: return 0
    ratio = lambda x, y: difflib.SequenceMatcher(None, x, y).ratio()
    full = ratio(" ".join(a), " ".join(b))
    sig = [t for t in a if len(t) > 1]
    cover = min(max(ratio(x, y) for y in b) for x in sig) if sig else 0
    if sig and cover < TOKEN_FLOOR: return round(min(full, STRONG_CAP), 3)  # общее слово («Динамо») не делает пару надежной
    return round(max(full, cover), 3)
