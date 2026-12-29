import type { ViewManifest } from '../api/types';

/**
 * Lado do Studio do embed do designer (decisão D3: um único designer, no Workstation). O Studio abre o Workstation num iframe
 * (`?embed=design|preview`) e fala com ele só por `postMessage` do tipo `seif.view-embed.v1`.
 *
 * - Uma mensagem só vale se `event.origin` for exatamente a origem configurada do Workstation **e** `event.source` for a janela
 *   do iframe que o Studio criou. Qualquer outra é ignorada, sem resposta.
 * - O Studio nunca envia `*`: o `load` vai só para a origem configurada, e só depois de o Workstation anunciar `ready`.
 * - O manifesto que volta é dado: o Studio o mostra, o compara e o manda ao servidor, que o valida. Nada nele é executado.
 */

export const EMBED_SCHEMA = 'seif.view-embed.v1';
export type EmbedMode = 'design' | 'preview';

/** Tipos que o Workstation envia ao Studio. */
export const FROM_FRAME = ['ready', 'update', 'validation', 'exported'] as const;
export type FromFrameType = (typeof FROM_FRAME)[number];

export type FromFrame =
  | { type: 'ready' }
  | { type: 'update'; manifest: ViewManifest; digest?: string }
  | { type: 'exported'; manifest: ViewManifest; digest?: string }
  | { type: 'validation'; valid: boolean; codes: string[] };

export interface LoadMessage { schema: typeof EMBED_SCHEMA; type: 'load'; manifest: ViewManifest }

export const MAX_MANIFEST_BYTES = 262_144;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const ALLOWED_KEYS = new Set(['schema', 'type', 'manifest', 'digest', 'valid', 'codes']);
const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);

export const embedUrl = (origin: string, mode: EmbedMode): string => `${origin}/?embed=${mode}`;

export const loadMessage = (manifest: ViewManifest): LoadMessage => ({ schema: EMBED_SCHEMA, type: 'load', manifest });

export interface FrameEvent { origin: string; source: unknown; data: unknown }
export type Rejection = 'origin' | 'source' | 'shape';
export type Accepted = { ok: true; message: FromFrame } | { ok: false; reason: Rejection };

function isManifest(v: unknown): v is ViewManifest {
  if (!isRecord(v) || typeof v.id !== 'string' || typeof v.title !== 'string' || !Number.isInteger(v.version)) return false;
  try { return JSON.stringify(v).length <= MAX_MANIFEST_BYTES; } catch { return false; }
}

/** Decide se um evento `message` é do Workstation que o Studio abriu. A ordem das checagens é fixa e para na primeira que falha. */
export function acceptFromFrame(event: FrameEvent, config: { origin: string; frame: unknown }): Accepted {
  if (event.origin !== config.origin) return { ok: false, reason: 'origin' };
  if (config.frame === null || config.frame === undefined || event.source !== config.frame) return { ok: false, reason: 'source' };
  const d = event.data;
  if (!isRecord(d) || d.schema !== EMBED_SCHEMA || typeof d.type !== 'string' || !(FROM_FRAME as readonly string[]).includes(d.type)) return { ok: false, reason: 'shape' };
  if (Object.keys(d).some((chave) => !ALLOWED_KEYS.has(chave))) return { ok: false, reason: 'shape' };
  if (d.digest !== undefined && !(typeof d.digest === 'string' && DIGEST.test(d.digest))) return { ok: false, reason: 'shape' };
  switch (d.type) {
    case 'ready':
      return 'manifest' in d || 'valid' in d || 'codes' in d ? { ok: false, reason: 'shape' } : { ok: true, message: { type: 'ready' } };
    case 'update':
    case 'exported':
      if (!isManifest(d.manifest) || 'valid' in d || 'codes' in d) return { ok: false, reason: 'shape' };
      return { ok: true, message: { type: d.type, manifest: d.manifest, ...(d.digest ? { digest: d.digest as string } : {}) } };
    default: {
      const codes = d.codes;
      if (typeof d.valid !== 'boolean' || !Array.isArray(codes) || codes.length > 100 || !codes.every((c) => typeof c === 'string' && c.length <= 40) || 'manifest' in d) {
        return { ok: false, reason: 'shape' };
      }
      return { ok: true, message: { type: 'validation', valid: d.valid, codes: codes as string[] } };
    }
  }
}
