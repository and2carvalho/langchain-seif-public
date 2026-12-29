import type { DiffEntry } from '../model/diff';
import { formatValue } from '../model/diff';

const MARK: Record<DiffEntry['kind'], string> = { added: '+', removed: '−', changed: '~' };
const CLASS: Record<DiffEntry['kind'], string> = { added: 'diff-add', removed: 'diff-del', changed: 'diff-chg' };

export function DiffView({ entries, empty = 'Nada muda.' }: { entries: DiffEntry[]; empty?: string }) {
  if (entries.length === 0) return <p className="empty" data-testid="diff-empty">{empty}</p>;
  return (
    <table className="diff" data-testid="diff">
      <tbody>
        {entries.map((e) => (
          <tr key={e.path} className={CLASS[e.kind]} data-kind={e.kind}>
            <td className="diff-mark" aria-label={e.kind}>{MARK[e.kind]}</td>
            <td><code>{e.path}</code></td>
            <td className="diff-before">{e.kind === 'added' ? '' : <code>{formatValue(e.before)}</code>}</td>
            <td className="diff-after">{e.kind === 'removed' ? '' : <code>{formatValue(e.after)}</code>}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
