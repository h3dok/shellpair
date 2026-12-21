import type { ReactNode } from "react";

/**
 * The message as the field shows it: the same characters, in the same places, with the markdown
 * marks coloured. It sits behind the (transparent) textarea, so only colours may change here, never
 * the weight, the font or the size: anything that moves a glyph would put the caret off the text.
 */
const MARK = "text-muted-foreground";
const HEADING = "text-sky-600 dark:text-sky-400";
const BOLD = "text-amber-600 dark:text-amber-400";
const CODE = "rounded-sm bg-muted text-emerald-600 dark:text-emerald-400";
const LINK = "text-sky-600 underline dark:text-sky-400";

const INLINE = /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(\[[^\]\n]+\]\([^)\n]*\))/g;

function inline(line: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of line.matchAll(INLINE)) {
    const at = m.index ?? 0;
    if (at > last) out.push(line.slice(last, at));
    const k = `${key}:${at}`;
    const [text] = m;
    if (m[1]) {
      out.push(
        <span key={k} className={CODE}>
          {text}
        </span>,
      );
    } else if (m[2]) {
      out.push(
        <span key={k}>
          <span className={MARK}>**</span>
          <span className={BOLD}>{text.slice(2, -2)}</span>
          <span className={MARK}>**</span>
        </span>,
      );
    } else {
      const close = text.indexOf("](");
      out.push(
        <span key={k}>
          <span className={MARK}>[</span>
          <span className={LINK}>{text.slice(1, close)}</span>
          <span className={MARK}>{text.slice(close)}</span>
        </span>,
      );
    }
    last = at + text.length;
  }
  if (last < line.length) out.push(line.slice(last));
  return out;
}

function line(text: string, key: string, fenced: boolean): ReactNode {
  if (fenced) return <span className="text-emerald-600 dark:text-emerald-400">{text}</span>;
  const heading = /^(\s{0,3}#{1,6}\s)(.*)$/.exec(text);
  if (heading) {
    return (
      <>
        <span className={MARK}>{heading[1]}</span>
        <span className={HEADING}>{heading[2]}</span>
      </>
    );
  }
  const quote = /^(\s*>\s?)(.*)$/.exec(text);
  if (quote) {
    return (
      <>
        <span className={MARK}>{quote[1]}</span>
        <span className="text-muted-foreground">{inline(quote[2], key)}</span>
      </>
    );
  }
  const item = /^(\s*(?:[-*+]|\d+[.)])\s)(.*)$/.exec(text);
  if (item) {
    return (
      <>
        <span className={HEADING}>{item[1]}</span>
        {inline(item[2], key)}
      </>
    );
  }
  return inline(text, key);
}

/** For each line: is it a fence, and is it code (a fence or between two fences)? */
function classify(rows: string[]) {
  const kinds: { fence: boolean; code: boolean }[] = [];
  let open = false;
  for (const text of rows) {
    const fence = /^\s*(```|~~~)/.test(text);
    kinds.push({ fence, code: open || fence });
    if (fence) open = !open;
  }
  return kinds;
}

export function MarkdownBackdrop({ value, className }: { value: string; className?: string }) {
  const rows = value.split("\n");
  const kinds = classify(rows);
  const lines = rows.map((text, i) => (
    <span key={i}>
      {i > 0 && "\n"}
      {kinds[i].fence ? (
        <span className={MARK}>{text}</span>
      ) : (
        line(text, String(i), kinds[i].code)
      )}
    </span>
  ));
  return (
    <div aria-hidden className={className}>
      {lines}
      {/* A last empty line takes room in the textarea; without a character it would not here. */}
      {"​"}
    </div>
  );
}
