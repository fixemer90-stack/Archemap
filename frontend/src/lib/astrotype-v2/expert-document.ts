import { z } from "zod";
const id = z.number().int().positive();
const group = z.object({ heading_id: id, body: z.array(id) });
const documentSchema = z.object({
  title: z.string(),
  blocks: z.array(z.object({ id, kind: z.string(), text: z.string() })).min(1),
  outline: z.object({
    title_id: id.nullable(),
    introduction: z.array(id),
    chapters: z.array(group.extend({ subsections: z.array(group) })),
  }),
});
export type ExpertBlock = z.infer<typeof documentSchema>["blocks"][number] & {
  subheading?: boolean;
};
// Only simple paired emphasis. Inline code and all other syntax stay literal.
export function expertSpans(text: string) {
  const result: { text: string; mark?: string }[] = [];
  let start = 0;
  for (const match of text.matchAll(
    /`[^`\r\n]*`|(?<![\\*])(\*\*?)(?![\s*])([^*`\r\n]+?)(?<!\s)\1(?!\*)/gu,
  )) {
    if (!match[1]) continue;
    if (match.index > start)
      result.push({ text: text.slice(start, match.index) });
    result.push({ text: match[2], mark: match[1] });
    start = match.index + match[0].length;
  }
  if (start < text.length) result.push({ text: text.slice(start) });
  return result;
}
const label = (text: string) =>
  expertSpans(text)
    .map((span) => span.text)
    .join("");
// Resolve only stored roles, never infer headings from prose or labels.
export function expertDocument(value: unknown) {
  const result = documentSchema.safeParse(value);
  if (!result.success) return null;
  const { title, blocks, outline } = result.data;
  const ids = [
    ...(outline.title_id === null ? [] : [outline.title_id]),
    ...outline.introduction,
    ...outline.chapters.flatMap((c) => [
      c.heading_id,
      ...c.body,
      ...c.subsections.flatMap((s) => [s.heading_id, ...s.body]),
    ]),
  ];
  if (
    ids.length !== blocks.length ||
    ids.some((id, i) => id !== blocks[i].id || id !== i + 1)
  )
    return null;
  const raw = (id: number) => blocks[id - 1];
  const block = (id: number) => {
    const b = raw(id);
    return ["h1", "h2", "h3"].includes(b.kind)
      ? { ...b, text: label(b.text) }
      : b;
  };
  if (outline.title_id !== null && raw(outline.title_id).text !== title)
    return null;
  return {
    title: label(title),
    titleId: outline.title_id,
    introduction: outline.introduction.map(block),
    chapters: outline.chapters.map((c) => ({
      heading: block(c.heading_id),
      body: [
        ...c.body.map(block),
        ...c.subsections.flatMap((s) => [
          { ...block(s.heading_id), subheading: true },
          ...s.body.map(block),
        ]),
      ],
    })),
  };
}
