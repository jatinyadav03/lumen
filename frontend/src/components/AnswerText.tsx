import type { ReactNode } from 'react';

/**
 * Renders the model's answer as React elements (never as HTML), supporting the small
 * markdown subset models use: paragraphs, "-"/"*"/"1." lists, **bold**, `code`, and
 * citation markers [n], which become buttons that highlight the source.
 */
export function AnswerText({ text, onCite, valid }: { text: string; onCite: (n: number) => void; valid: (n: number) => boolean }) {
  const blocks = text.trim().split(/\n{2,}/);
  return (
    <div className="answer-text">
      {blocks.map((block, i) => {
        const lines = block.split('\n');
        const isList = lines.every((l) => /^\s*([-*•]|\d+[.)])\s+/.test(l) || !l.trim());
        if (isList) {
          const ordered = /^\s*\d/.test(lines[0] ?? '');
          const items = lines.filter((l) => l.trim()).map((l, j) => (
            <li key={j}>{inline(l.replace(/^\s*([-*•]|\d+[.)])\s+/, ''), onCite, valid)}</li>
          ));
          return ordered ? <ol key={i}>{items}</ol> : <ul key={i}>{items}</ul>;
        }
        return <p key={i}>{lines.map((l, j) => [j > 0 && <br key={`b${j}`} />, ...inline(l, onCite, valid)])}</p>;
      })}
    </div>
  );
}

function inline(text: string, onCite: (n: number) => void, valid: (n: number) => boolean): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /\[(\d{1,2})\]|\*\*(.+?)\*\*|`([^`]+)`/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let k = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[1]) {
      const n = Number(m[1]);
      out.push(
        valid(n) ? (
          <button key={k++} className="cite" onClick={() => onCite(n)} title={`Show source ${n}`}>{n}</button>
        ) : null,
      );
    } else if (m[2]) out.push(<strong key={k++}>{m[2]}</strong>);
    else if (m[3]) out.push(<code key={k++}>{m[3]}</code>);
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}
