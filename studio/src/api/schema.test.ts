import openapiTS, { astToString } from 'openapi-typescript';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { ENDPOINTS } from './hooks';

const openapi = JSON.parse(readFileSync(resolve(process.cwd(), '../docs/openapi.json'), 'utf-8')) as { paths: Record<string, Record<string, unknown>> };

describe('cliente gerado do OpenAPI', () => {
  it('schema.d.ts é o que openapi-typescript gera hoje de docs/openapi.json (rode npm run gen:api quando mudar)', async () => {
    const ast = await openapiTS(openapi as unknown as Parameters<typeof openapiTS>[0]);
    const gerado = astToString(ast);
    const atual = readFileSync(resolve(process.cwd(), 'src/api/schema.d.ts'), 'utf-8');
    const semCabecalho = (t: string) => t.replace(/^\/\*\*[\s\S]*?\*\/\n/, '').trim();
    expect(semCabecalho(atual)).toBe(semCabecalho(gerado));
  });

  it('cada endpoint que o Studio usa existe no OpenAPI', () => {
    for (const caminho of Object.values(ENDPOINTS)) expect(openapi.paths[caminho], caminho).toBeDefined();
    expect(openapi.paths['/api/projeto/views/{view_id}']).toHaveProperty('put');
    expect(openapi.paths['/api/projeto/views/pacote']).toHaveProperty('get');
  });
});
