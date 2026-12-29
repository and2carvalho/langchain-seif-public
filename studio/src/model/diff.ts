/** Diferença estrutural entre dois valores JSON, para mostrar o que uma escrita vai mudar antes de aplicá-la. */

export type DiffKind = 'added' | 'removed' | 'changed';
export interface DiffEntry { path: string; kind: DiffKind; before?: unknown; after?: unknown }

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);

export const sameJson = (a: unknown, b: unknown): boolean => {
  if (a === b) return true;
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((x, i) => sameJson(x, b[i]));
  if (isRecord(a) && isRecord(b)) {
    const ka = Object.keys(a);
    return ka.length === Object.keys(b).length && ka.every((k) => k in b && sameJson(a[k], b[k]));
  }
  return false;
};

/** Objetos descem por chave; listas são comparadas inteiras (a ordem faz parte do valor). Ordem de saída: caminho. */
export function diffJson(before: unknown, after: unknown, path = ''): DiffEntry[] {
  if (sameJson(before, after)) return [];
  if (isRecord(before) && isRecord(after)) {
    const chaves = [...new Set([...Object.keys(before), ...Object.keys(after)])].sort();
    return chaves.flatMap((chave) => {
      const sub = path ? `${path}.${chave}` : chave;
      if (!(chave in before)) return [{ path: sub, kind: 'added' as const, after: after[chave] }];
      if (!(chave in after)) return [{ path: sub, kind: 'removed' as const, before: before[chave] }];
      return diffJson(before[chave], after[chave], sub);
    });
  }
  return [{ path: path || '(raiz)', kind: 'changed', before, after }];
}

/** Só os campos que o formulário envia: o "antes" é o valor atual do mesmo campo; ausente conta como adicionado. */
export function diffPatch(current: Record<string, unknown> | null, patch: Record<string, unknown>): DiffEntry[] {
  const entradas: DiffEntry[] = [];
  for (const [campo, depois] of Object.entries(patch)) {
    if (depois === undefined) continue;
    if (current === null || !(campo in current) || current[campo] === null || current[campo] === undefined) {
      if (depois !== null && depois !== '') entradas.push({ path: campo, kind: 'added', after: depois });
    } else if (!sameJson(current[campo], depois)) {
      entradas.push(...diffJson(current[campo], depois, campo));
    }
  }
  return entradas.sort((a, b) => a.path.localeCompare(b.path));
}

export function formatValue(valor: unknown): string {
  if (valor === undefined) return '';
  if (typeof valor === 'string') return valor;
  return JSON.stringify(valor);
}
