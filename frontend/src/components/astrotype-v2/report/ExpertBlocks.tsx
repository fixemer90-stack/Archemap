import {
  expertSpans,
  type ExpertBlock,
} from "@/lib/astrotype-v2/expert-document";
import { V2GlossaryText } from "./V2GlossaryText";

// Treat the manuscript as text, including any embedded links or HTML.
export function ExpertBlocks({
  blocks,
  career = false,
}: {
  blocks: ExpertBlock[];
  career?: boolean;
}) {
  return blocks.map(({ id, text, subheading, kind }) =>
    subheading ? (
      <h3
        key={id}
        id={career ? `career-block-${id}` : `self-subsection-${id}`}
        tabIndex={career ? -1 : undefined}
        style={career ? { scrollMarginTop: "4rem" } : undefined}
        data-expert-block={id}
        className="pt-4 text-xl font-semibold leading-snug text-text-primary"
      >
        {text}
      </h3>
    ) : kind === "hr" ? (
      <hr key={id} className="my-6 border-border-default" />
    ) : (
      <p
        key={id}
        data-expert-block={id}
        className="whitespace-pre-wrap [overflow-wrap:anywhere]"
      >
        {kind === "code"
          ? text
          : expertSpans(text).map((part, i) => {
              const Tag =
                part.mark === "**"
                  ? "strong"
                  : part.mark === "*"
                    ? "em"
                    : "span";
              return (
                <Tag key={i}>
                  <V2GlossaryText text={part.text} />
                </Tag>
              );
            })}
      </p>
    ),
  );
}
