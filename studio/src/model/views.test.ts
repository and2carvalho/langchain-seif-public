import { describe, expect, it } from 'vitest';
import { newViewTemplate, pendingView, projectRefOf } from './views';
import { descriptor } from '../test/helpers';

describe('views', () => {
  it('a referência do projeto é a que o servidor publica em projeto.ref, sem derivar do nome', () => {
    expect(projectRefOf(descriptor)).toBe('project:lcs:exemplo');
    const outro = { ...descriptor, projeto: { ...descriptor.projeto, nome: 'Outro Nome', ref: 'project:lcs:publicado-pelo-servidor' } };
    expect(projectRefOf(outro)).toBe('project:lcs:publicado-pelo-servidor');
    expect(newViewTemplate(outro, 'nova', 'Nova')).toMatchObject({ project: { ref: 'project:lcs:publicado-pelo-servidor' } });
  });
  it('o modelo de view nova tem os campos obrigatórios e nenhuma fonte, endereço ou credencial', () => {
    const m = newViewTemplate(descriptor, 'nova', 'Nova');
    expect(m).toMatchObject({ schema: 'seif.view.v1', id: 'nova', version: 1, title: 'Nova', compat: { renderer: '1.0.0', components: { text: '1.0.0' } } });
    expect(Object.keys(m)).not.toContain('sources');
    expect(JSON.stringify(m)).not.toMatch(/https?:|token|\/Users\//);
  });
  it('pendência da view vem do descritor', () => {
    const [a, b] = [descriptor.views!.find((v) => v.id === 'auditoria')!, descriptor.views!.find((v) => v.id === 'visao-geral')!];
    expect(pendingView(a, descriptor)).toBe(true);
    expect(pendingView(b, descriptor)).toBe(false);
  });
});
