import { useState } from 'react';
import { useCapabilityEvents, useCapabilityRequests, useDecideCapabilityRequest } from '../api/hooks';
import type { ConnectionStore } from '../api/session';

export function CapabilitiesTab({ store }: { store: ConnectionStore }) {
  const requests = useCapabilityRequests(store);
  const events = useCapabilityEvents(store);
  const decide = useDecideCapabilityRequest(store);
  const [owner, setOwner] = useState('');
  const [decision, setDecision] = useState('');
  const [reason, setReason] = useState('');

  return (
    <section aria-label="Solicitações de capacidades">
      <h2>Capacidades SEIF</h2>
      <div className="small">
        <label>Owner <input value={owner} onChange={(e) => setOwner(e.target.value)} /></label>
        <label>Decisão RATIFIED <input value={decision} onChange={(e) => setDecision(e.target.value)} /></label>
        <label>Motivo da rejeição <input value={reason} onChange={(e) => setReason(e.target.value)} /></label>
      </div>
      {requests.isError && <p className="error" role="alert">{requests.error.message}</p>}
      <ul>
        {(requests.data ?? []).filter((item) => item.status === 'requested').map((item) => (
          <li key={item.id}>
            <code>{item.id}</code> · {item.role} · {item.action}
            <button disabled={!owner || !decision || decide.isPending} onClick={() => decide.mutate({ id: item.id, decision: 'approve', owner, ratifiedDecision: decision })}>Aprovar</button>
            <button disabled={!owner || decide.isPending} onClick={() => decide.mutate({ id: item.id, decision: 'reject', owner, reason })}>Recusar</button>
          </li>
        ))}
      </ul>
      {decide.isError && <p className="error" role="alert">{decide.error.message}</p>}
      <h3>Eventos allow/deny</h3>
      <ul>
        {(events.data ?? []).map((item, index) => (
          <li key={`${item.timestamp ?? index}-${item.agent}-${item.action ?? ''}`} className={item.decision === 'allow' ? 'ok' : 'error'}>
            {item.decision}: {item.agent} · {item.action ?? 'sem ação'}
          </li>
        ))}
      </ul>
    </section>
  );
}
