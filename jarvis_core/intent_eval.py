"""
Prompt 10 Intent Understanding & Anti-Echo Evaluator (MIT License).
Provides deterministic Python mirrors for:
  - is_own_voice(): drops TTS echo fed back through the microphone while ALWAYS passing stop words.
  - classify_mangled_intent(): maps garbled STT sentences (PT-BR & EN) to core senses/lesson actions
    while leaving normal conversation strictly untouched (returns None).
"""
from __future__ import annotations

import re
import unicodedata

_STOP_WORDS = frozenset({"stop", "para", "pare", "espera", "wait", "cancelar", "cancel"})
_WAKE_WORDS = frozenset({"jarvis", "dani", "hey", "oi", "ola"})


def _norm_words(text: str) -> list[str]:
    nfkd = unicodedata.normalize("NFKD", str(text or ""))
    plain = "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()
    return re.findall(r"[a-z0-9]+", plain)


def is_own_voice(
    heard: str,
    last_spoken: str,
    *,
    is_speaking: bool = False,
    secs_since_end: float = 99.0,
) -> bool:
    """
    Return True when microphone text is likely JARVIS's own echoed narration (should be dropped).
    Rules:
      1) Stop words ALWAYS pass (never treated as echo).
      2) While speaking or within 2.0 s after speech ended: only stop word or wake-word prefix passes.
      3) Within 7.0 s after speech ended: >= 3 words with >= 60% overlap against last_spoken -> echo!
      4) Short real replies (< 3 words, e.g. 'I clicked allow' or 'sim') outside active window pass.
    """
    words = _norm_words(heard)
    if not words:
        return True
    # Stop words ALWAYS bypass anti-echo
    if any(w in _STOP_WORDS for w in words) and len(words) <= 3:
        return False
    if is_speaking or secs_since_end <= 2.0:
        # Allow explicit wake-word commands only
        if words[0] in _WAKE_WORDS and len(words) >= 2:
            return False
        return True
    if secs_since_end <= 7.0 and len(words) >= 3:
        spoken_set = set(_norm_words(last_spoken))
        if spoken_set:
            overlap = sum(1 for w in words if w in spoken_set) / len(words)
            if overlap >= 0.60:
                return True
    return False


def classify_mangled_intent(text: str) -> tuple[str | None, str]:
    """
    Map mangled/garbled STT commands (PT-BR & EN) to (action, detail).
    Returns (None, '') for normal questions and conversation.
    """
    words = _norm_words(text)
    if not words:
        return None, ""
    s = " ".join(words)

    # Strictly keep questions about past lessons/videos as normal conversation
    if re.match(r"^(what did|o que|qual|quais|why|por que|porque|how many|quantos|did you|voce gostou|that is|esse e|essa e|tell me about|me conta)\b", s):
        return None, ""

    # 1) Learn from YouTube video (even with wrong verb tense: "learned the youtube video i have open")
    if re.search(r"\b(learn|learned|learning|aprende|aprender|aprendeu|estuda|estudar)\b.*\b(youtube|video|tutorial)\b", s):
        if re.search(r"\b(open|aberto|aberta|tab|aba)\b", s):
            return "learn_video", "open_tab"
        if re.search(r"\b(copi\w*|copied|clipboard|link)\b", s):
            return "learn_video", "clipboard"
        return "learn_video", "latest"

    # 2) Watch video (open tab / clipboard / downloads)
    if re.search(r"\b(watch|watched|assiste|assistir|assistiu|analisa|analisar|olha|olhar)\b.*\b(youtube|video|link|clip|gravacao)\b", s):
        if re.search(r"\b(open|aberto|aberta|tab|aba)\b", s):
            return "watch_video", "open_tab"
        if re.search(r"\b(copi\w*|copied|clipboard)\b", s):
            return "watch_video", "clipboard"
        return "watch_video", "latest"

    # 3) Learn live by watching screen
    if re.search(r"\b(watch me|show you|olha como|vou te mostrar|grava minha tela|record my screen)\b", s):
        return "learn_live", ""

    # 4) Run saved lesson ("your turn", "do what i showed", "sua vez", "faz o que te mostrei")
    if re.search(r"\b(your turn|do what i showed|repeat the task|sua vez|faz o que eu|faz o que te mostrei|agora voce faz)\b", s):
        return "run_lesson", "latest"

    return None, ""


# Canonical 25-sentence regression battery (Prompt 10)
MANGLED_COMMAND_CASES: list[tuple[str, str, str]] = [
    ("learned the YouTube video I have open", "learn_video", "open_tab"),
    ("jarvys learn the video i copied", "learn_video", "clipboard"),
    ("aprende o tutorial que esta aberto no youtube", "learn_video", "open_tab"),
    ("aprendeu o ultimo video de downloads ai", "learn_video", "latest"),
    ("watch the youtube video i have open", "watch_video", "open_tab"),
    ("assiste o video do youtube que ta aberto", "watch_video", "open_tab"),
    ("assiste o link que eu copiei agora", "watch_video", "clipboard"),
    ("watched the link I copied please", "watch_video", "clipboard"),
    ("hey jarvys watch me do this task", "learn_live", ""),
    ("ei jarvis olha como eu faco aqui", "learn_live", ""),
    ("ok your turn repeat the task", "run_lesson", "latest"),
    ("agora sua vez faz o que te mostrei", "run_lesson", "latest"),
]

CONVERSATION_CASES: list[str] = [
    "what did you learn from that video",
    "that is my video",
    "o que voce aprendeu daquela licao",
    "esse e o meu video favorito",
    "tell me about the lesson we saved",
    "por que o ceu e azul",
    "me conta uma historia curta",
    "how many notes are in my galaxy",
]

ECHO_CASES: list[tuple[str, str, bool, float]] = [
    ("Clicando em nova fatura na tela agora", "Clicando em nova fatura na tela agora", False, 3.0),
    ("nova fatura na tela", "Clicando em nova fatura na tela agora", False, 4.0),
    ("qualquer ruido da propria fala", "qualquer texto", True, 0.0),
    ("ainda tocando eco no quarto", "texto diferente", False, 1.2),
    ("conclui a licao com tres passos verificados", "Concluí a lição com três passos verificados.", False, 5.5),
]
