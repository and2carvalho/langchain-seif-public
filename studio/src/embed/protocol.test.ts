import { describe, expect, it } from 'vitest';
import { EMBED_SCHEMA, acceptFromFrame, embedUrl, loadMessage } from './protocol';
import type { ViewManifest } from '../api/types';

const ORIGEM = 'http://127.0.0.1:5173';
const janela = {};
const manifesto: ViewManifest = { schema: 'seif.view.v1', id: 'visao-geral', version: 2, title: 'Visão geral' };
const evento = (data: unknown, extra: Partial<{ origin: string; source: unknown }> = {}) => ({ origin: ORIGEM, source: janela, data, ...extra });
const aceitar = (e: ReturnType<typeof evento>) => acceptFromFrame(e, { origin: ORIGEM, frame: janela });

describe('seif.view-embed.v1 do lado do Studio', () => {
  it('abre o Workstation em ?embed=design|preview na origem configurada', () => {
    expect(embedUrl(ORIGEM, 'design')).toBe('http://127.0.0.1:5173/?embed=design');
    expect(embedUrl(ORIGEM, 'preview')).toBe('http://127.0.0.1:5173/?embed=preview');
    expect(loadMessage(manifesto)).toEqual({ schema: EMBED_SCHEMA, type: 'load', manifest: manifesto });
  });

  it('aceita ready, update, validation e exported do Workstation', () => {
    const digest = 'sha256:' + 'a'.repeat(64);
    expect(aceitar(evento({ schema: EMBED_SCHEMA, type: 'ready' }))).toEqual({ ok: true, message: { type: 'ready' } });
    expect(aceitar(evento({ schema: EMBED_SCHEMA, type: 'update', manifest: manifesto }))).toEqual({ ok: true, message: { type: 'update', manifest: manifesto } });
    expect(aceitar(evento({ schema: EMBED_SCHEMA, type: 'exported', manifest: manifesto, digest }))).toEqual({ ok: true, message: { type: 'exported', manifest: manifesto, digest } });
    expect(aceitar(evento({ schema: EMBED_SCHEMA, type: 'validation', valid: false, codes: ['R5'] }))).toEqual({ ok: true, message: { type: 'validation', valid: false, codes: ['R5'] } });
  });

  it('ignora origem errada, mesmo com a mensagem perfeita', () => {
    const boa = { schema: EMBED_SCHEMA, type: 'exported', manifest: manifesto };
    for (const origin of ['http://127.0.0.1:5174', 'http://localhost:5173', 'https://127.0.0.1:5173', 'null', '*', 'http://127.0.0.1:5173.exemplo.com', '']) {
      expect(aceitar(evento(boa, { origin }))).toEqual({ ok: false, reason: 'origin' });
    }
  });

  it('ignora quem não é a janela do iframe do Studio', () => {
    const boa = { schema: EMBED_SCHEMA, type: 'ready' };
    expect(aceitar(evento(boa, { source: {} }))).toEqual({ ok: false, reason: 'source' });
    expect(aceitar(evento(boa, { source: null }))).toEqual({ ok: false, reason: 'source' });
    expect(acceptFromFrame(evento(boa), { origin: ORIGEM, frame: null })).toEqual({ ok: false, reason: 'source' });
  });

  it.each([
    ['sem schema', { type: 'ready' }],
    ['schema de outra versão', { schema: 'seif.view-embed.v2', type: 'ready' }],
    ['tipo que o Workstation não envia', { schema: EMBED_SCHEMA, type: 'load', manifest: manifesto }],
    ['chave fora do contrato', { schema: EMBED_SCHEMA, type: 'ready', extra: 1 }],
    ['ready com manifesto', { schema: EMBED_SCHEMA, type: 'ready', manifest: manifesto }],
    ['update sem manifesto', { schema: EMBED_SCHEMA, type: 'update' }],
    ['manifesto sem id', { schema: EMBED_SCHEMA, type: 'update', manifest: { version: 1, title: 'x' } }],
    ['version fracionária', { schema: EMBED_SCHEMA, type: 'update', manifest: { ...manifesto, version: 1.5 } }],
    ['digest malformado', { schema: EMBED_SCHEMA, type: 'exported', manifest: manifesto, digest: 'abc' }],
    ['validation sem codes', { schema: EMBED_SCHEMA, type: 'validation', valid: true }],
    ['validation com codes que não são texto', { schema: EMBED_SCHEMA, type: 'validation', valid: true, codes: [1] }],
    ['manifesto maior que 256 KiB', { schema: EMBED_SCHEMA, type: 'update', manifest: { ...manifesto, descricao: 'x'.repeat(262_144) } }],
    ['texto', 'olá'],
    ['lista', []],
    ['nulo', null],
  ])('ignora forma inválida: %s', (_nome, data) => {
    expect(aceitar(evento(data))).toEqual({ ok: false, reason: 'shape' });
  });
});
