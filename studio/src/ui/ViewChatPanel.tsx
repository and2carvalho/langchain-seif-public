import { useEffect, useMemo, useState } from 'react';
import type { FormEvent } from 'react';
import {
  resolveViewApproach,
  StudioViewChatClient,
} from '../api/chat';
import type {
  BootPlan,
  ChatMessage,
  ChatStreamEvent,
  StudioChatClient,
} from '../api/chat';
import { store as defaultStore, useConnection } from '../api/session';
import type { ConnectionStore } from '../api/session';

export interface ViewChatPanelProps {
  viewId: string;
  store?: ConnectionStore;
  chatClient?: StudioChatClient | null;
  initialPlan?: BootPlan | null;
  initialAvailable?: boolean | null;
  initialCollapsed?: boolean;
}

export function applyStreamEvent(prev: ChatMessage[], ev: ChatStreamEvent): ChatMessage[] {
  switch (ev.kind) {
    case 'text.started':
      if (prev.some((m) => m.id === ev.messageId)) return prev;
      return [...prev, { id: ev.messageId, role: 'assistant', text: '', streaming: true }];
    case 'text.delta': {
      const idx = prev.findIndex((m) => m.id === ev.messageId);
      if (idx === -1) {
        return [...prev, { id: ev.messageId, role: 'assistant', text: ev.delta, streaming: true }];
      }
      return prev.map((m, i) => (i === idx ? { ...m, text: m.text + ev.delta, streaming: true } : m));
    }
    case 'text.ended': {
      const idx = prev.findIndex((m) => m.id === ev.messageId);
      if (idx === -1) {
        return [...prev, { id: ev.messageId, role: 'assistant', text: ev.text, streaming: false }];
      }
      return prev.map((m, i) => (i === idx ? { ...m, text: ev.text || m.text, streaming: false } : m));
    }
    case 'execution.failed':
      return [...prev, { id: `err-${prev.length}`, role: 'system', text: ev.message, error: ev.message }];
    case 'execution.succeeded':
    case 'execution.interrupted':
      return prev.map((m) => (m.streaming ? { ...m, streaming: false } : m));
    default:
      return prev;
  }
}

export function ViewChatPanel({
  viewId,
  store = defaultStore,
  chatClient,
  initialPlan = null,
  initialAvailable = null,
  initialCollapsed = true,
}: ViewChatPanelProps) {
  const conn = useConnection(store);
  const [collapsed, setCollapsed] = useState(initialCollapsed);
  const [plan, setPlan] = useState<BootPlan | null>(initialPlan);
  const [available, setAvailable] = useState<boolean>(initialAvailable ?? false);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const client = useMemo<StudioChatClient | null>(() => {
    if (chatClient !== undefined) return chatClient;
    if (!conn.connected) return null;
    try {
      return new StudioViewChatClient(store.getApi(), store.credentials);
    } catch {
      return null;
    }
  }, [chatClient, conn.connected, store]);

  useEffect(() => {
    if (collapsed) return;
    if (!client) {
      setAvailable(false);
      setPlan(initialPlan);
      setSessionId(null);
      return;
    }
    const ctl = new AbortController();
    Promise.all([
      client.getBootPlan(ctl.signal).catch(() => null),
      client.getStatus(ctl.signal).catch(() => ({ available: false })),
    ]).then(([loadedPlan, st]) => {
      if (ctl.signal.aborted) return;
      if (loadedPlan) setPlan(loadedPlan);
      setAvailable(st.available);
      setError(null);
    });
    return () => ctl.abort();
  }, [collapsed, client, initialPlan]);

  useEffect(() => {
    if (!client || !sessionId || !available) return;
    const ctl = new AbortController();
    client.updateContext(sessionId, 'studio', viewId, ctl.signal).catch(() => undefined);
    return () => ctl.abort();
  }, [client, sessionId, viewId, available]);

  useEffect(() => {
    if (!client || !sessionId || !available) return;
    const ctl = new AbortController();
    client.subscribeEvents(
      sessionId,
      (ev) => {
        setMessages((prev) => applyStreamEvent(prev, ev));
        if (ev.kind === 'execution.succeeded' || ev.kind === 'execution.failed' || ev.kind === 'execution.interrupted') {
          setBusy(false);
        }
      },
      ctl.signal,
    ).catch(() => {
      if (!ctl.signal.aborted) setBusy(false);
    });
    return () => ctl.abort();
  }, [client, sessionId, available]);

  const approach = useMemo(() => resolveViewApproach(plan, 'studio', viewId), [plan, viewId]);
  const canSend = available && Boolean(client) && (chatClient !== undefined || Boolean(conn.credentials.operator));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const text = draft.trim();
    if (!text || !client || !canSend || busy) return;
    setError(null);
    setBusy(true);
    setDraft('');
    setMessages((prev) => [...prev, { id: `user-${Date.now()}`, role: 'user', text }]);
    try {
      let sid = sessionId;
      if (!sid) {
        const created = await client.createSession('studio', viewId);
        sid = created.session.id;
        setSessionId(sid);
      }
      await client.sendMessage(sid, text, 'studio', viewId);
    } catch (err) {
      setBusy(false);
      setError(err instanceof Error ? err.message : 'chat indisponível');
    }
  };

  const stop = async () => {
    if (!client || !sessionId) return;
    await client.interrupt(sessionId).catch(() => undefined);
    setBusy(false);
  };

  return (
    <aside className={`view-chat-dock${collapsed ? ' is-collapsed' : ''}`} aria-label="Chat da view">
      <header className="view-chat-header">
        <button
          type="button"
          className="view-chat-toggle"
          aria-expanded={!collapsed}
          aria-controls="studio-view-chat-body"
          onClick={() => setCollapsed((c) => !c)}
        >
          <span>{collapsed ? '▸' : '▾'}</span>
          <strong>Chat da view</strong>
          <code className="view-chat-id">{viewId}</code>
        </button>
        <span className={`view-chat-badge ${available ? 'is-ok' : 'is-warn'}`}>
          {available ? approach.adapter : 'chat indisponível'}
        </span>
      </header>

      {!collapsed && (
        <div id="studio-view-chat-body" className="view-chat-body">
          <div className="view-chat-approach" data-testid="view-chat-approach">
            {approach.declared ? (
              <>
                <span className="view-chat-chip">{approach.adapter}</span>
                <span className="view-chat-chip">perfil: {approach.contextProfile}</span>
                {approach.prompt && <span className="view-chat-chip">prompt: {approach.prompt}</span>}
                {approach.skill && <span className="view-chat-chip">skill: {approach.skill}</span>}
              </>
            ) : (
              <>
                <span className="view-chat-chip is-muted">sem abordagem para esta view</span>
                <span className="muted small">
                  Herança do topo: adapter <code>{approach.adapter}</code> · perfil <code>{approach.contextProfile}</code>
                  {approach.role ? <> · papel <code>{approach.role}</code></> : null}
                  {approach.contextSource ? <> · fonte <code>{approach.contextSource}</code></> : null}
                </span>
              </>
            )}
          </div>

          {!available && (
            <p className="view-chat-unavailable" role="status">
              chat indisponível
            </p>
          )}

          {available && !canSend && (
            <p className="view-chat-unavailable" role="status">
              Conecte-se com token de operador para enviar mensagens no chat.
            </p>
          )}

          {error && <p className="error small" role="alert">{error}</p>}

          <div className="view-chat-messages" role="log" aria-live="polite" aria-label="Mensagens do chat">
            {messages.length === 0 ? (
              <p className="muted small">
                {canSend
                  ? 'Envie uma mensagem para conversar com o adapter no contexto desta view.'
                  : 'Conecte-se à API com OpenCode configurado para iniciar o chat.'}
              </p>
            ) : (
              messages.map((m) => (
                <div key={m.id} className={`view-chat-msg view-chat-msg-${m.role}`}>
                  <span className="view-chat-role">{m.role === 'user' ? 'Você' : m.role === 'assistant' ? approach.adapter : 'Sistema'}</span>
                  <p>{m.text || (m.streaming ? '…' : '')}</p>
                </div>
              ))
            )}
          </div>

          <form className="view-chat-form" onSubmit={submit}>
            <label htmlFor="studio-view-chat-input" className="sr-only">Mensagem para o adapter</label>
            <input
              id="studio-view-chat-input"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder={canSend ? `Perguntar sobre ${viewId}…` : 'chat indisponível'}
              disabled={!canSend || busy}
              autoComplete="off"
            />
            {busy ? (
              <button type="button" onClick={stop}>Parar</button>
            ) : (
              <button type="submit" disabled={!canSend || !draft.trim()}>Enviar</button>
            )}
          </form>
        </div>
      )}
    </aside>
  );
}
