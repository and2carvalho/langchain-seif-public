import { describe, expect, it, vi } from 'vitest';
import { ApiError, createApi, fill, headersFor, parseApiBase, parseError, parseLoopbackBase } from './client';
import { ConnectionStore } from './session';

describe('base da API em loopback', () => {
  it.each(['http://127.0.0.1:8000', 'http://localhost:8000', 'http://[::1]:8000', 'http://127.0.0.1:8000/'])('aceita %s', (url) => {
    expect(parseLoopbackBase(url)).not.toBeNull();
  });
  it.each(['http://exemplo.com', 'http://192.168.0.2:8000', 'ftp://127.0.0.1', 'http://u:p@127.0.0.1:8000', 'http://127.0.0.1:8000/api', 'http://127.0.0.1:8000/?x=1', 'texto', 'http://127.0.0.1.exemplo.com'])('recusa %s', (url) => {
    expect(parseLoopbackBase(url)).toBeNull();
    expect(() => createApi(url, () => ({}))).toThrow();
  });
  it('aceita API remota só por HTTPS e quando a URL exata foi publicada', () => {
    const declarada = ['https://studio.node.example.invalid:8443'];
    expect(parseApiBase(declarada[0], declarada)?.origin).toBe(declarada[0]);
    expect(parseApiBase('http://studio.node.example.invalid:8443', declarada)).toBeNull();
    expect(parseApiBase('https://other.node.example.invalid:8443', declarada)).toBeNull();
  });
});

describe('cabeçalhos por papel', () => {
  const todos = { operator: 'op', observer: 'ob', approver: 'ap' };
  it('leitura prefere o observador; escrita é só do operador; aprovações usam aprovador ou observador', () => {
    expect(headersFor('read', todos)).toEqual({ 'X-Observer-Token': 'ob' });
    expect(headersFor('read', { operator: 'op' })).toEqual({ 'X-Operator-Token': 'op' });
    expect(headersFor('write', todos)).toEqual({ 'X-Operator-Token': 'op' });
    expect(headersFor('write', { observer: 'ob' })).toEqual({});
    expect(headersFor('approvals', todos)).toEqual({ 'X-Approver-Token': 'ap' });
    expect(headersFor('approvals', { observer: 'ob' })).toEqual({ 'X-Observer-Token': 'ob' });
    expect(headersFor('read', {})).toEqual({});
  });
});

describe('erros do framework', () => {
  it('lê os quatro formatos de corpo de erro', () => {
    expect(parseError(401, { erro: { codigo: 'token_operador_invalido', mensagem: 'Token inválido' } })).toMatchObject({ status: 401, code: 'token_operador_invalido', message: 'Token inválido' });
    expect(parseError(422, { detail: { erro: { codigo: 'view_invalida', mensagem: 'R7', violacoes: [{ codigo: 'R7', caminho: 'a', mensagem: 'm' }] } } }).violations).toHaveLength(1);
    expect(parseError(409, { detail: { mensagem: 'Há arquivos pendentes' } }).message).toBe('Há arquivos pendentes');
    expect(parseError(404, { detail: 'Equipe inexistente' }).message).toBe('Equipe inexistente');
    expect(parseError(422, { detail: [{ loc: ['body', 'nome'], msg: 'campo obrigatório' }] }).message).toContain('body.nome');
    expect(parseError(500, null).message).toBe('HTTP 500');
    // o handler do framework põe o str() do dict de `detail` na mensagem
    const pendente = "{'mensagem': 'Há arquivos de segurança pendentes de aceite local.', 'pendente_de_aceite': [{'arquivo': 'x'}]}";
    expect(parseError(409, { erro: { codigo: 'http_409', mensagem: pendente } }).message).toBe('Há arquivos de segurança pendentes de aceite local.');
    expect(parseError(409, { erro: { codigo: 'x', mensagem: 'texto comum' } }).message).toBe('texto comum');
  });
});

describe('caminhos do OpenAPI', () => {
  it('preenche e codifica parâmetros', () => {
    expect(fill('/api/equipes/{equipe_id}', { equipe_id: 3 })).toBe('/api/equipes/3');
    expect(fill('/api/projeto/views/{view_id}', { view_id: 'a/b' })).toBe('/api/projeto/views/a%2Fb');
    expect(() => fill('/api/equipes/{equipe_id}')).toThrow(/equipe_id/);
  });
});

describe('requisições', () => {
  it('manda o token só no cabeçalho, sem cookie, sem URL, sem seguir redirect', async () => {
    const fetchImpl = vi.fn(async () => new Response('{"ok":true}', { status: 200 }));
    const api = createApi('http://127.0.0.1:8000', () => ({ operator: 'segredo' }), fetchImpl as unknown as typeof fetch);
    await api.request('PUT', '/api/projeto/views/x', { body: { a: 1 } });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('http://127.0.0.1:8000/api/projeto/views/x');
    expect(url).not.toContain('segredo');
    expect(init).toMatchObject({ method: 'PUT', credentials: 'omit', redirect: 'error', cache: 'no-store' });
    expect((init.headers as Record<string, string>)['X-Operator-Token']).toBe('segredo');
  });
  it('recusa caminho que sai da origem e traduz falha de rede e HTTP', async () => {
    const api = createApi('http://127.0.0.1:8000', () => ({}), (async () => { throw new TypeError('rede'); }) as unknown as typeof fetch);
    await expect(api.request('GET', 'http://outra.exemplo/x')).rejects.toThrow(/fora da origem/);
    await expect(api.request('GET', '/api/projeto')).rejects.toMatchObject({ code: 'sem_conexao' });
    const falha = createApi('http://127.0.0.1:8000', () => ({}), (async () => new Response('{"erro":{"codigo":"x","mensagem":"m"}}', { status: 403 })) as unknown as typeof fetch);
    await expect(falha.request('GET', '/api/projeto')).rejects.toBeInstanceOf(ApiError);
  });
});

describe('tokens só em memória', () => {
  it('conectar não escreve em storage, cookie nem URL, e desconectar apaga os tokens', () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    const antesDaUrl = window.location.href;
    const s = new ConnectionStore();
    expect(s.connect({ apiBase: 'http://127.0.0.1:8000', workstationOrigin: 'http://127.0.0.1:5173', credentials: { operator: ' segredo ', observer: '' } })).toBeNull();
    expect(s.credentials()).toEqual({ operator: 'segredo' });
    expect(setItem).not.toHaveBeenCalled();
    expect(document.cookie).toBe('');
    expect(window.location.href).toBe(antesDaUrl);
    expect(JSON.stringify(Object.entries(localStorage)) + JSON.stringify(Object.entries(sessionStorage))).not.toContain('segredo');
    s.disconnect();
    expect(s.credentials()).toEqual({});
    expect(s.getState().connected).toBe(false);
    expect(() => s.getApi()).toThrow();
  });
  it('recusa API ou Workstation fora do loopback', () => {
    const s = new ConnectionStore();
    expect(s.connect({ apiBase: 'http://exemplo.com:8000', workstationOrigin: 'http://127.0.0.1:5173', credentials: {} })).toMatch(/loopback/);
    expect(s.connect({ apiBase: 'http://127.0.0.1:8000', workstationOrigin: 'https://exemplo.com', credentials: {} })).toMatch(/Workstation/);
    expect(s.getState().connected).toBe(false);
  });

  it('aceita somente API e Workstation HTTPS publicados, antes de guardar tokens', async () => {
    const api = 'https://studio.node.example.invalid:8443';
    const station = 'https://studio.node.example.invalid:10000';
    const s = new ConnectionStore();
    expect(s.connect({ apiBase: api, workstationOrigin: station, credentials: { operator: 'segredo' } })).toMatch(/declarada/);
    expect(s.connect({ apiBase: api, workstationOrigin: 'https://evil.example:10000', credentials: { operator: 'segredo' } }, { api: [api], workstation: [station] })).toMatch(/Workstation/);
    expect(s.getState().connected).toBe(false);

    const fetchImpl = vi.fn(async () => new Response('{"ok":true}', { status: 200 }));
    expect(s.connect({ apiBase: api, workstationOrigin: station, credentials: { operator: ' segredo ' } }, { api: [api], workstation: [station] })).toBeNull();
    const connectedApi = createApi(api, () => ({ operator: 'segredo' }), fetchImpl as unknown as typeof fetch, [api]);
    await connectedApi.request('GET', '/api/projeto');
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    const chamada = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(chamada[1].headers).toMatchObject({ 'X-Operator-Token': 'segredo' });

    const deniedFetch = vi.fn();
    expect(() => createApi('https://evil.example:8443', () => ({ operator: 'segredo' }), deniedFetch as unknown as typeof fetch, [api])).toThrow(/declarada/);
    expect(deniedFetch).not.toHaveBeenCalled();
  });
});
