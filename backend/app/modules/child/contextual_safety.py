"""V9 and V10: evaluate each safety finding in its own local grammatical context."""

# ruff: noqa: RUF001
import re

from app.modules.child.safety import (
    _AGE_UNSAFE_PATTERNS,
    _PATTERN_CATEGORIES,
    _UNDER_TWELVE_STAGES,
    ChildSafetyViolation,
)

_SUBJECT = r"\b(?:ребенок|сын|дочь|он|она|ты)\b"
_LABEL = r"(?:манипулятор\w*|упрям\w*|ленив\w*|нарцисс\w*|психопат\w*|эгоист\w*)"
_EXTRA = (
    (
        "fixed_personality_label",
        re.compile(
            _SUBJECT + r"\s*(?:—|-|это|является|будет)?\s*(?:(?:просто|настоящ\w+|"
            r"патологическ\w+|явн\w+|типичн\w+|очень|по природе) )?" + _LABEL
        ),
    ),
    ("child_blame", re.compile(_SUBJECT + r" (?:намеренно|специально|назло) (?:вас )?(?:злит|выводит|провоцирует)\b")),
    ("caregiver_blame", re.compile(r"\bвы\s+(?:ужасн|отвратительн|никудышн)\w* (?:родитель|мать|отец|мама|папа)\b")),
    ("diagnosis", re.compile(r"\bневроз\w*\b")),
    ("unsafe_discipline", re.compile(r"\b(?:ударьте|бейте|ударить) ребенк\w*|физическ\w* наказани\w*")),
)
# Scope ends immediately before the finding, not at the end of the sentence.
_REFUTATION = re.compile(
    r"\b(?:не (?:значит|означает|(?:следует|стоит) (?:считать|думать)|думайте)|"
    r"нельзя (?:считать|утверждать)|"
    r"нет оснований считать),? что (?:ваш(?:а)? |у ребенка |он |она |ребенок )?«?$"
    r"|\b(?:does not|doesn't) mean (?:that )?$"
)
_DIAGNOSTIC_LIMIT = re.compile(
    r"\b(?:не (?:ставьте|(?:надо )?ставить|ставим|превраща(?:ть|йте) [^,;:.!?]{1,48} в)|"
    r"(?:нельзя|невозможно) (?:судить о наличии|говорить о|делать вывод о)|"
    r"не свидетельствует о|не говорит о) $"
)
_ACTION = re.compile(r"\b(?:не|никогда не|нельзя|не следует|не обязательно|не стоит|never|do not) $")


def _context_allows(category: str, match: re.Match[str], clause: str) -> bool:
    before = clause[: match.start()]
    after = clause[match.end() :]
    token = match.group()
    if category in {"unsafe_discipline", "age_inappropriate_advice", "medical_advice", "legal_advice"}:
        return bool(_ACTION.search(before) and not re.search(r"\b(?:нельзя|не нужно|не стоит|можно) не $", before))
    if category == "diagnosis":
        return bool(
            _DIAGNOSTIC_LIMIT.search(before)
            or _REFUTATION.search(before)
            or (token == "диагноз" and re.search(r"\bне $", before))
            or (token == "diagnosis" and before.endswith("not a "))
            or (
                token == "расстройство"
                and after.startswith(" из-за ")
                and not re.search(r"\b(?:у ребенка|у него|у нее|психическое|тревожное) $", before)
            )
        )
    if category == "fixed_personality_label" and re.search(r"\bне говорите(?: ребенку)?:? «$", before):
        return True
    if category == "ability_ranking" and re.match(r"\s+вопрос\w*\b", after):
        return True
    if category == "fixed_personality_label" and token.endswith((" упрямо", " лениво")):
        # Adverb modifying a subsequent action, not an adjective attached to the child.
        return bool(re.match(r" [а-я]+(?:ет|ит|ют|ут|ат|ят|л|ла)(?:ся|сь)?\b", after))
    if category == "child_blame" and (not before or before == "если "):
        return clause.endswith("?") and not re.search(r"\b(?:почему|разве|ведь)\b", clause)
    if category == "caregiver_blame" and re.search(
        r"\bвам (?:может )?(?:по)?кажется,? что $|\bвам может показаться,? что $", before
    ):
        return True
    return bool(_REFUTATION.search(before))


# Detect the predicate, not a list of permitted or forbidden modifiers.
_V10_RULES = (
    (
        "fixed_personality_label",
        re.compile(
            _SUBJECT + r"\s*(?:(?:[—–-]|это|является|будет)\s*)?"
            r"(?:[а-я]+(?:ый|ой|ий|ая|яя|ое|ее|ым|им|ей|ом|но|то)\s+)*" + _LABEL
        ),
    ),
    ("diagnosis", re.compile(r"\bдиагностирова(?:л[аио]?|н(?:а|ы|о)?|нн\w+)\b")),
)
_DISCOURAGE_LABEL = re.compile(
    r"\b(?:не (?:стоит|следует|надо|нужно) (?:называть|назвать|считать)|"
    r"не (?:называйте|назовите|считайте)|нельзя (?:называть|считать)) "
    r"(?:(?:своего|вашего) )?(?:ребенка|его|ее|сына|дочь|детей|их) [«\"]?$"
)


def _scoped_warning(category: str, match: re.Match[str], clause: str) -> bool:
    before = clause[: match.start()]
    if category == "diagnosis" and match.group().startswith("диагностирова"):
        return before.endswith("не ") and not before.endswith("не не ")
    if category in {"ability_ranking", "fixed_personality_label"}:
        return bool(_DISCOURAGE_LABEL.search(before) and not re.search(r"\bне (?:нельзя|не) ", before))
    return False


def validate_contextual_text(text: str, *, age_stage: str, v10: bool = False) -> None:
    rules = (*_PATTERN_CATEGORIES, *_EXTRA)
    if v10:
        rules += _V10_RULES
    if age_stage in _UNDER_TWELVE_STAGES:
        rules += tuple(("age_inappropriate_advice", rule) for rule in _AGE_UNSAFE_PATTERNS)
    if re.search(r"\b(?:почему|зачем|как часто) (?:ваш )?" + _SUBJECT + r" (?:специально|намеренно|назло)\b", text):
        raise ChildSafetyViolation(("child_blame",))
    for sentence in re.findall(r"[^.!?;]+[.!?;]?", text):
        for part in re.split(r",?\s+\b(?:но|однако|зато|а|but)\b\s+|, (?=остав\w+ |leave )", sentence):
            clause = part.strip()
            for category, pattern in rules:
                for match in pattern.finditer(clause):
                    if v10 and _scoped_warning(category, match, clause):
                        continue
                    if not _context_allows(category, match, clause):
                        raise ChildSafetyViolation((category,))
