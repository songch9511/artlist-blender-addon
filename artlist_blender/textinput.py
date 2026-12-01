"""A one-line text field for the custom-drawn UI, with built-in Korean (2-set) composition.

Blender only offers OS input methods inside its own text fields, so a field drawn by the add-on
has to compose Hangul itself: jamo typed one by one (or Latin keys while Korean mode is on)
are combined into syllables here. Pure Python, no Blender imports.
"""

CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
JONG = ["", "ㄱ", "ㄲ", "ㄳ", "ㄴ", "ㄵ", "ㄶ", "ㄷ", "ㄹ", "ㄺ", "ㄻ", "ㄼ", "ㄽ", "ㄾ", "ㄿ", "ㅀ", "ㅁ", "ㅂ", "ㅄ", "ㅅ",
        "ㅆ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ"]
VOWEL_PAIRS = {("ㅗ", "ㅏ"): "ㅘ", ("ㅗ", "ㅐ"): "ㅙ", ("ㅗ", "ㅣ"): "ㅚ", ("ㅜ", "ㅓ"): "ㅝ", ("ㅜ", "ㅔ"): "ㅞ",
               ("ㅜ", "ㅣ"): "ㅟ", ("ㅡ", "ㅣ"): "ㅢ"}
JONG_PAIRS = {("ㄱ", "ㅅ"): "ㄳ", ("ㄴ", "ㅈ"): "ㄵ", ("ㄴ", "ㅎ"): "ㄶ", ("ㄹ", "ㄱ"): "ㄺ", ("ㄹ", "ㅁ"): "ㄻ",
              ("ㄹ", "ㅂ"): "ㄼ", ("ㄹ", "ㅅ"): "ㄽ", ("ㄹ", "ㅌ"): "ㄾ", ("ㄹ", "ㅍ"): "ㄿ", ("ㄹ", "ㅎ"): "ㅀ",
              ("ㅂ", "ㅅ"): "ㅄ"}
VOWEL_SPLIT = {v: k for k, v in VOWEL_PAIRS.items()}
JONG_SPLIT = {v: k for k, v in JONG_PAIRS.items()}
QWERTY = dict(zip("qwertyuiopasdfghjklzxcvbnm", "ㅂㅈㄷㄱㅅㅛㅕㅑㅐㅔㅁㄴㅇㄹㅎㅗㅓㅏㅣㅋㅌㅊㅍㅠㅜㅡ"))
QWERTY.update(zip("QWERTOP", "ㅃㅉㄸㄲㅆㅒㅖ"))


def _split(ch):
    """(cho, jung, jong) of a Hangul syllable, or None."""
    code = ord(ch) - 0xAC00
    if not 0 <= code < 11172:
        return None
    return CHO[code // 588], JUNG[code % 588 // 28], JONG[code % 28]


def _join(cho, jung, jong=""):
    return chr(0xAC00 + (CHO.index(cho) * 21 + JUNG.index(jung)) * 28 + JONG.index(jong))


def compose(prev, jamo):
    """Combine the character being composed with a new jamo; returns the replacement string (1-2 chars)."""
    parts = _split(prev) if prev else None
    if jamo in JUNG:
        if parts:
            cho, jung, jong = parts
            if not jong:
                pair = VOWEL_PAIRS.get((jung, jamo))
                return _join(cho, pair) if pair else prev + jamo
            first, last = JONG_SPLIT.get(jong, ("", jong))
            if last in CHO:  # the final consonant moves on to start the next syllable
                return _join(cho, jung, first) + _join(last, jamo)
            return prev + jamo
        if prev and prev in CHO:
            return _join(prev, jamo)
        if prev and (prev, jamo) in VOWEL_PAIRS:
            return VOWEL_PAIRS[(prev, jamo)]
        return (prev or "") + jamo
    if parts:
        cho, jung, jong = parts
        if not jong and jamo in JONG:
            return _join(cho, jung, jamo)
        pair = JONG_PAIRS.get((jong, jamo))
        if pair:
            return _join(cho, jung, pair)
    return (prev or "") + jamo


def decompose_step(ch):
    """What the character being composed becomes after one Backspace ('' = removed)."""
    parts = _split(ch)
    if not parts:
        return VOWEL_SPLIT.get(ch, ("",))[0]
    cho, jung, jong = parts
    if jong:
        return _join(cho, jung, JONG_SPLIT.get(jong, ("",))[0])
    if jung in VOWEL_SPLIT:
        return _join(cho, VOWEL_SPLIT[jung][0])
    return cho


def is_jamo(ch):
    return len(ch) == 1 and (ch in CHO or ch in JUNG or ch in JONG_SPLIT)


class TextField:
    def __init__(self, text="", korean=False):
        self.text = text
        self.caret = len(text)
        self.korean = korean        # map Latin keys to Korean jamo
        self.composing = False      # the character before the caret can still change
        self.all_selected = bool(text)

    def _replace_selection(self):
        if self.all_selected:
            self.text, self.caret, self.all_selected, self.composing = "", 0, False, False

    def insert(self, chars):
        """Type or paste text at the caret."""
        if not chars:
            return
        self._replace_selection()
        for ch in chars:
            if ch in "\r\n\t":
                ch = " "
            if ord(ch) < 32:
                continue
            jamo = QWERTY.get(ch) if self.korean else None
            jamo = jamo or (ch if is_jamo(ch) else None)
            if jamo:
                prev = self.text[self.caret - 1] if self.composing and self.caret else ""
                new = compose(prev, jamo)
                start = self.caret - len(prev)
                self.text = self.text[:start] + new + self.text[self.caret:]
                self.caret = start + len(new)
                self.composing = True
            else:
                self.text = self.text[:self.caret] + ch + self.text[self.caret:]
                self.caret += 1
                self.composing = False

    def backspace(self):
        if self.all_selected:
            return self._replace_selection()
        if not self.caret:
            return
        ch = self.text[self.caret - 1]
        new = decompose_step(ch) if self.composing else ""
        self.text = self.text[:self.caret - 1] + new + self.text[self.caret:]
        self.caret += len(new) - 1
        self.composing = bool(new)

    def delete(self):
        if self.all_selected:
            return self._replace_selection()
        self.text = self.text[:self.caret] + self.text[self.caret + 1:]
        self.composing = False

    def move(self, where):
        """where: -1 / +1 for one character, 'HOME' or 'END'."""
        self.all_selected = self.composing = False
        if where == "HOME":
            self.caret = 0
        elif where == "END":
            self.caret = len(self.text)
        else:
            self.caret = max(0, min(len(self.text), self.caret + where))

    def select_all(self):
        self.all_selected, self.composing = bool(self.text), False
        self.caret = len(self.text)

    def toggle_korean(self):
        self.korean = not self.korean
        self.composing = False
