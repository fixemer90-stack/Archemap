import { ReaderHelp } from "@/components/report/reader-help";
import {
  REPORT_GLOSSARY,
  type ReportGlossaryTerm,
} from "@/lib/glossary/report-glossary";

const V2_INLINE_TERMS: ReportGlossaryTerm[] = [
  "Натальная карта",
  "Управитель ASC",
  "Профиль аспектов",
  "Сеть ключевых аспектов",
  "Сеть аспектов",
  "Тип домов",
  "Ориентация карты",
  "Ретроградность",
  "Асцендент",
  "Модальность",
  "Стихия",
  "Планета",
  "Аспект",
  "Квадрант",
  "Градус",
  "Знак",
  "Дом",
  "Орб",
  "MC",
];

const TERM_PATTERN = new RegExp(
  `(?<![\\p{L}\\p{N}_])(${V2_INLINE_TERMS.map(escapeRegExp).join("|")})(?![\\p{L}\\p{N}_])`,
  "giu",
);

interface V2GlossaryTextProps {
  text: string;
}

export function V2GlossaryText({ text }: V2GlossaryTextProps) {
  const parts = splitGlossaryText(text);
  return (
    <>
      {parts.map((part, index) => renderPart(part, `${index}:${String(part)}`))}
    </>
  );
}

export function V2GlossaryTerm({
  term,
  label,
}: {
  term: ReportGlossaryTerm;
  label?: string;
}) {
  const entry = REPORT_GLOSSARY[term];
  return (
    <ReaderHelp term={term} label={label} title={entry.title} kind="self">
      <dl className="space-y-3">
        <div>
          <dt className="font-semibold text-text-primary">Что это</dt>
          <dd>{entry.definition}</dd>
        </div>
        <div>
          <dt className="font-semibold text-text-primary">
            Зачем это в отчёте
          </dt>
          <dd>{entry.reportMeaning}</dd>
        </div>
        <div>
          <dt className="font-semibold text-text-primary">Пример</dt>
          <dd>{entry.example}</dd>
        </div>
      </dl>
    </ReaderHelp>
  );
}

export function v2GlossaryTermFor(text: string): ReportGlossaryTerm | null {
  const normalized = text.toLocaleLowerCase("ru-RU");
  return (
    V2_INLINE_TERMS.find(
      (term) => term.toLocaleLowerCase("ru-RU") === normalized,
    ) ?? null
  );
}

function splitGlossaryText(text: string): Array<string | ReportGlossaryTerm> {
  const parts: Array<string | ReportGlossaryTerm> = [];
  let lastIndex = 0;
  for (const match of text.matchAll(TERM_PATTERN)) {
    const matched = match[0];
    const index = match.index ?? 0;
    if (index > lastIndex) {
      parts.push(text.slice(lastIndex, index));
    }
    parts.push(matched);
    lastIndex = index + matched.length;
  }
  if (lastIndex < text.length) {
    parts.push(text.slice(lastIndex));
  }
  return parts;
}

function renderPart(part: string | ReportGlossaryTerm, key: string) {
  const term = v2GlossaryTermFor(part);
  if (!term) {
    return part;
  }
  return <V2GlossaryTerm key={key} term={term} label={part} />;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
