import { headersFor } from './client';
import type { Api, Credentials } from './client';

export interface BootPlanView {
  surface: 'workstation' | 'studio';
  view_id: string;
  adapter: string;
  context_profile: string;
  prompt?: string;
  skill?: string;
}

export interface BootPlan {
  schema: string;
  workspace?: string;
  manifest_present?: boolean;
  adapter: { id: string; model_env?: string };
  context: { source: string; bootstrap_profile: string; role?: string };
  views?: BootPlanView[];
}

export interface ResolvedViewApproach {
  surface: 'workstation' | 'studio';
  viewId: string;
  declared: boolean;
  adapter: string;
  contextProfile: string;
  role?: string;
  contextSource?: string;
  modelEnv?: string;
  prompt?: string;
  skill?: string;
}

export interface ChatStatus {
  available: boolean;
  reason?: string;
}

export interface ChatSessionInfo {
  id: string;
  title: string;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  text: string;
  streaming?: boolean;
  error?: string;
}

export type ChatStreamEvent =
  | { kind: 'connected' }
  | { kind: 'text.started'; messageId: string }
  | { kind: 'text.delta'; messageId: string; delta: string }
  | { kind: 'text.ended'; messageId: string; text: string }
  | { kind: 'execution.started' }
  | { kind: 'execution.succeeded' }
  | { kind: 'execution.failed'; message: string }
  | { kind: 'execution.interrupted' };

export interface StudioChatClient {
  getBootPlan(signal?: AbortSignal): Promise<BootPlan>;
  getStatus(signal?: AbortSignal): Promise<ChatStatus>;
  createSession(surface: 'workstation' | 'studio', viewId: string, signal?: AbortSignal): Promise<{ session: ChatSessionInfo; approach: ResolvedViewApproach }>;
  updateContext(sessionId: string, surface: 'workstation' | 'studio', viewId: string, signal?: AbortSignal): Promise<ResolvedViewApproach>;
  sendMessage(sessionId: string, text: string, surface: 'workstation' | 'studio', viewId: string, signal?: AbortSignal): Promise<unknown>;
  interrupt(sessionId: string, signal?: AbortSignal): Promise<void>;
  subscribeEvents(sessionId: string, onEvent: (ev: ChatStreamEvent) => void, signal: AbortSignal): Promise<void>;
}

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const str = (v: unknown): string | undefined => (typeof v === 'string' && v.length > 0 ? v : undefined);

export function resolveViewApproach(
  plan: BootPlan | null,
  surface: 'workstation' | 'studio',
  viewId: string,
): ResolvedViewApproach {
  const topAdapter = plan?.adapter?.id ?? 'opencode';
  const topProfile = plan?.context?.bootstrap_profile ?? 'standard';
  const topRole = plan?.context?.role;
  const topSource = plan?.context?.source ?? 'seif.agent-context.v1';
  const modelEnv = plan?.adapter?.model_env;

  const match = plan?.views?.find((v) => v.surface === surface && v.view_id === viewId);
  if (match) {
    return {
      surface,
      viewId,
      declared: true,
      adapter: match.adapter || topAdapter,
      contextProfile: match.context_profile || topProfile,
      role: topRole,
      contextSource: topSource,
      modelEnv,
      prompt: match.prompt,
      skill: match.skill,
    };
  }
  return {
    surface,
    viewId,
    declared: false,
    adapter: topAdapter,
    contextProfile: topProfile,
    role: topRole,
    contextSource: topSource,
    modelEnv,
  };
}

function parseApproachPayload(raw: unknown, surface: 'workstation' | 'studio', viewId: string): ResolvedViewApproach {
  if (!isRecord(raw)) return resolveViewApproach(null, surface, viewId);
  return {
    surface: raw.surface === 'workstation' ? 'workstation' : 'studio',
    viewId: str(raw.view_id) ?? viewId,
    declared: Boolean(raw.declared),
    adapter: str(raw.adapter) ?? 'opencode',
    contextProfile: str(raw.context_profile) ?? 'standard',
    role: str(raw.role),
    contextSource: str(raw.context_source),
    modelEnv: str(raw.model_env),
    prompt: str(raw.prompt),
    skill: str(raw.skill),
  };
}

export function parseOpenCodeChatEvent(rawData: string): ChatStreamEvent | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(rawData);
  } catch {
    return null;
  }
  if (!isRecord(parsed) || typeof parsed.type !== 'string') return null;
  const data = isRecord(parsed.data) ? parsed.data : {};
  switch (parsed.type) {
    case 'server.connected':
      return { kind: 'connected' };
    case 'session.text.started':
      return { kind: 'text.started', messageId: str(data.assistantMessageID) ?? 'assistant' };
    case 'session.text.delta': {
      const delta = typeof data.delta === 'string' ? data.delta : '';
      return delta ? { kind: 'text.delta', messageId: str(data.assistantMessageID) ?? 'assistant', delta } : null;
    }
    case 'session.text.ended':
      return { kind: 'text.ended', messageId: str(data.assistantMessageID) ?? 'assistant', text: typeof data.text === 'string' ? data.text : '' };
    case 'session.execution.started':
      return { kind: 'execution.started' };
    case 'session.execution.succeeded':
      return { kind: 'execution.succeeded' };
    case 'session.execution.interrupted':
      return { kind: 'execution.interrupted' };
    case 'session.execution.failed': {
      const errObj = isRecord(data.error) ? data.error : null;
      return { kind: 'execution.failed', message: (errObj && str(errObj.message)) ?? str(data.message) ?? 'Execução falhou.' };
    }
    default:
      return null;
  }
}

function parseSseChunks(buffer: string): { frames: string[]; rest: string } {
  const frames: string[] = [];
  let start = 0;
  const re = /\r?\n\r?\n/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(buffer))) {
    frames.push(buffer.slice(start, m.index));
    start = m.index + m[0].length;
  }
  return { frames, rest: buffer.slice(start) };
}

export class StudioViewChatClient implements StudioChatClient {
  constructor(
    private readonly api: Api,
    private readonly getCredentials: () => Credentials,
    private readonly fetchImpl: typeof fetch = (...args) => fetch(...args),
  ) {}

  getBootPlan(signal?: AbortSignal): Promise<BootPlan> {
    return this.api.request<BootPlan>('GET', '/api/boot/plan', { intent: 'read', signal });
  }

  getStatus(signal?: AbortSignal): Promise<ChatStatus> {
    return this.api.request<ChatStatus>('GET', '/api/chat/status', { intent: 'read', signal });
  }

  async createSession(
    surface: 'workstation' | 'studio',
    viewId: string,
    signal?: AbortSignal,
  ): Promise<{ session: ChatSessionInfo; approach: ResolvedViewApproach }> {
    const raw = await this.api.request<{ session: ChatSessionInfo; approach: unknown }>('POST', '/api/chat/sessions', {
      intent: 'write',
      body: { surface, view_id: viewId },
      signal,
    });
    return {
      session: raw.session,
      approach: parseApproachPayload(raw.approach, surface, viewId),
    };
  }

  async updateContext(
    sessionId: string,
    surface: 'workstation' | 'studio',
    viewId: string,
    signal?: AbortSignal,
  ): Promise<ResolvedViewApproach> {
    const raw = await this.api.request<{ approach: unknown }>('POST', `/api/chat/sessions/${encodeURIComponent(sessionId)}/context`, {
      intent: 'write',
      body: { surface, view_id: viewId },
      signal,
    });
    return parseApproachPayload(raw.approach, surface, viewId);
  }

  sendMessage(
    sessionId: string,
    text: string,
    surface: 'workstation' | 'studio',
    viewId: string,
    signal?: AbortSignal,
  ): Promise<unknown> {
    return this.api.request('POST', `/api/chat/sessions/${encodeURIComponent(sessionId)}/messages`, {
      intent: 'write',
      body: { text, surface, view_id: viewId },
      signal,
    });
  }

  async interrupt(sessionId: string, signal?: AbortSignal): Promise<void> {
    await this.api.request('POST', `/api/chat/sessions/${encodeURIComponent(sessionId)}/interrupt`, {
      intent: 'write',
      body: {},
      signal,
    });
  }

  async subscribeEvents(
    sessionId: string,
    onEvent: (ev: ChatStreamEvent) => void,
    signal: AbortSignal,
  ): Promise<void> {
    const url = new URL('/api/chat/events', this.api.baseUrl);
    url.searchParams.set('session_id', sessionId);
    const res = await this.fetchImpl(url.toString(), {
      method: 'GET',
      headers: { Accept: 'text/event-stream', ...headersFor('write', this.getCredentials()) },
      signal,
      credentials: 'omit',
      cache: 'no-store',
      redirect: 'error',
    });
    if (!res.ok || !res.body) throw new Error('Stream de chat indisponível.');
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    try {
      while (!signal.aborted) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const { frames, rest } = parseSseChunks(buf);
        buf = rest;
        for (const frame of frames) {
          const dataLines = frame
            .split(/\r?\n/)
            .filter((line) => line.startsWith('data:'))
            .map((line) => line.slice(5).trimStart());
          if (!dataLines.length) continue;
          const ev = parseOpenCodeChatEvent(dataLines.join('\n'));
          if (ev) onEvent(ev);
        }
      }
    } finally {
      await reader.cancel().catch(() => undefined);
    }
  }
}
