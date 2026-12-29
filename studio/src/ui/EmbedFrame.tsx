import { useEffect, useRef, useState } from 'react';
import type { ViewManifest } from '../api/types';
import { acceptFromFrame, embedUrl, loadMessage } from '../embed/protocol';
import type { EmbedMode, FromFrame } from '../embed/protocol';

export interface EmbedFrameProps {
  /** Origem exata do Workstation (loopback). */
  origin: string;
  mode: EmbedMode;
  /** O manifesto a editar ou visualizar; ao mudar, o Studio manda um novo `load`. */
  manifest: ViewManifest | null;
  onMessage: (message: Exclude<FromFrame, { type: 'ready' }>) => void;
}

/** O designer do Workstation num iframe. Mensagens de outra origem ou de outra janela são ignoradas e só contadas. */
export function EmbedFrame({ origin, mode, manifest, onMessage }: EmbedFrameProps) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [ready, setReady] = useState(false);
  const [ignored, setIgnored] = useState(0);
  const latest = useRef({ manifest, onMessage });
  latest.current = { manifest, onMessage };

  useEffect(() => {
    setReady(false);
    const listener = (event: MessageEvent): void => {
      const accepted = acceptFromFrame({ origin: event.origin, source: event.source, data: event.data }, { origin, frame: frame.current?.contentWindow });
      if (!accepted.ok) { setIgnored((n) => n + 1); return; }
      if (accepted.message.type === 'ready') { setReady(true); return; }
      latest.current.onMessage(accepted.message);
    };
    window.addEventListener('message', listener);
    return () => window.removeEventListener('message', listener);
  }, [origin, mode]);

  // Só depois do `ready`, e só para a origem configurada (nunca '*').
  useEffect(() => {
    if (ready && manifest && frame.current?.contentWindow) frame.current.contentWindow.postMessage(loadMessage(manifest), origin);
  }, [ready, manifest, origin]);

  return (
    <div className="embed" data-testid="embed">
      <div className="embed-status muted small">
        {ready ? 'Designer conectado.' : 'Aguardando o Workstation anunciar que está pronto.'}
        {' '}<span data-testid="embed-ignored">{ignored}</span> mensagem(ns) ignorada(s) por origem ou forma.
      </div>
      <iframe
        ref={frame}
        key={`${origin}|${mode}`}
        title="Designer de views do Workstation"
        src={embedUrl(origin, mode)}
        sandbox="allow-scripts allow-same-origin allow-forms"
        referrerPolicy="no-referrer"
        data-testid="embed-frame"
      />
    </div>
  );
}
