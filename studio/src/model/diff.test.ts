import { describe, expect, it } from 'vitest';
import { diffJson, diffPatch, sameJson } from './diff';

describe('diff estrutural', () => {
  it('objetos descem por chave e a saída é ordenada', () => {
    const antes = { a: 1, b: { c: 'x', d: [1, 2] }, e: true };
    const depois = { a: 2, b: { c: 'x', d: [1, 3] }, f: null };
    expect(diffJson(antes, depois)).toEqual([
      { path: 'a', kind: 'changed', before: 1, after: 2 },
      { path: 'b.d', kind: 'changed', before: [1, 2], after: [1, 3] },
      { path: 'e', kind: 'removed', before: true },
      { path: 'f', kind: 'added', after: null },
    ]);
  });
  it('valores iguais não geram nada, independente da ordem das chaves', () => {
    expect(diffJson({ a: 1, b: [1, { c: 2 }] }, { b: [1, { c: 2 }], a: 1 })).toEqual([]);
    expect(sameJson([1, 2], [2, 1])).toBe(false);
  });
  it('diffPatch compara só os campos enviados com o valor atual', () => {
    const atual = { nome: 'atendimento', descricao: '', liberacao: 'quarentena', extra: 1 };
    expect(diffPatch(atual, { liberacao: 'liberado' })).toEqual([{ path: 'liberacao', kind: 'changed', before: 'quarentena', after: 'liberado' }]);
    expect(diffPatch(atual, { descricao: 'Nova' })).toEqual([{ path: 'descricao', kind: 'changed', before: '', after: 'Nova' }]);
    expect(diffPatch({ nome: 'a' }, { descricao: 'Nova' })).toEqual([{ path: 'descricao', kind: 'added', after: 'Nova' }]);
    expect(diffPatch(atual, { nome: 'atendimento' })).toEqual([]);
    expect(diffPatch(null, { perfil_id: 3 })).toEqual([{ path: 'perfil_id', kind: 'added', after: 3 }]);
  });
});
