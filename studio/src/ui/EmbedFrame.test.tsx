import { act, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { EmbedFrame } from './EmbedFrame';
import { EMBED_SCHEMA } from '../embed/protocol';
import type { ViewManifest } from '../api/types';

const ORIGEM = 'http://127.0.0.1:5173';
const manifesto: ViewManifest = { schema: 'seif.view.v1', id: 'visao-geral', version: 1, title: 'Visão geral' };

/** Um iframe falso: a janela do iframe real do jsdom, com `postMessage` espiado. */
function montar(onMessage = vi.fn()) {
  render(<EmbedFrame origin={ORIGEM} mode="design" manifest={manifesto} onMessage={onMessage} />);
  const iframe = screen.getByTestId('embed-frame') as HTMLIFrameElement;
  const enviada = vi.spyOn(iframe.contentWindow!, 'postMessage').mockImplementation(() => undefined);
  const dizer = (data: unknown, origin = ORIGEM, source: unknown = iframe.contentWindow) =>
    act(() => { window.dispatchEvent(new MessageEvent('message', { data, origin, source: source as MessageEventSource | null })); });
  return { iframe, enviada, dizer, onMessage };
}

describe('iframe do designer', () => {
  it('abre o Workstation em ?embed=design com sandbox e sem referrer', () => {
    const { iframe } = montar();
    expect(iframe.getAttribute('src')).toBe(`${ORIGEM}/?embed=design`);
    expect(iframe.getAttribute('sandbox')).toBe('allow-scripts allow-same-origin allow-forms');
    expect(iframe.getAttribute('referrerpolicy')).toBe('no-referrer');
  });

  it('não envia nada antes do ready; depois do ready manda o load só para a origem configurada', () => {
    const { enviada, dizer } = montar();
    expect(enviada).not.toHaveBeenCalled();
    dizer({ schema: EMBED_SCHEMA, type: 'ready' });
    expect(enviada).toHaveBeenCalledTimes(1);
    expect(enviada).toHaveBeenCalledWith({ schema: EMBED_SCHEMA, type: 'load', manifest: manifesto }, ORIGEM);
    expect(enviada.mock.calls.every(([, alvo]) => (alvo as unknown) !== '*')).toBe(true);
  });

  it('mensagem de origem errada é ignorada: não dispara load, não chega ao pai e é contada', () => {
    const { enviada, dizer, onMessage } = montar();
    dizer({ schema: EMBED_SCHEMA, type: 'ready' }, 'http://127.0.0.1:9999');
    dizer({ schema: EMBED_SCHEMA, type: 'exported', manifest: { ...manifesto, version: 9 } }, 'http://exemplo.com');
    expect(enviada).not.toHaveBeenCalled();
    expect(onMessage).not.toHaveBeenCalled();
    expect(screen.getByTestId('embed-ignored')).toHaveTextContent('2');
    expect(screen.getByTestId('embed')).toHaveTextContent('Aguardando o Workstation');
  });

  it('mensagem da origem certa mas de outra janela também é ignorada', () => {
    const { enviada, dizer, onMessage } = montar();
    dizer({ schema: EMBED_SCHEMA, type: 'ready' }, ORIGEM, window);
    dizer({ schema: EMBED_SCHEMA, type: 'update', manifest: manifesto }, ORIGEM, null);
    expect(enviada).not.toHaveBeenCalled();
    expect(onMessage).not.toHaveBeenCalled();
    expect(screen.getByTestId('embed-ignored')).toHaveTextContent('2');
  });

  it('entrega update, validation e exported válidos ao Studio', () => {
    const { dizer, onMessage } = montar();
    dizer({ schema: EMBED_SCHEMA, type: 'ready' });
    dizer({ schema: EMBED_SCHEMA, type: 'validation', valid: true, codes: [] });
    dizer({ schema: EMBED_SCHEMA, type: 'exported', manifest: { ...manifesto, version: 2 } });
    expect(onMessage.mock.calls.map(([m]) => m.type)).toEqual(['validation', 'exported']);
    expect(screen.getByTestId('embed')).toHaveTextContent('Designer conectado.');
    expect(screen.getByTestId('embed-ignored')).toHaveTextContent('0');
  });

  it('um manifesto novo vira um novo load', () => {
    const onMessage = vi.fn();
    const { rerender } = render(<EmbedFrame origin={ORIGEM} mode="design" manifest={manifesto} onMessage={onMessage} />);
    const iframe = screen.getByTestId('embed-frame') as HTMLIFrameElement;
    const enviada = vi.spyOn(iframe.contentWindow!, 'postMessage').mockImplementation(() => undefined);
    act(() => { window.dispatchEvent(new MessageEvent('message', { data: { schema: EMBED_SCHEMA, type: 'ready' }, origin: ORIGEM, source: iframe.contentWindow })); });
    expect(enviada).toHaveBeenCalledTimes(1);
    const outro = { ...manifesto, id: 'outra', title: 'Outra' };
    rerender(<EmbedFrame origin={ORIGEM} mode="design" manifest={outro} onMessage={onMessage} />);
    expect(enviada).toHaveBeenLastCalledWith({ schema: EMBED_SCHEMA, type: 'load', manifest: outro }, ORIGEM);
  });
});
