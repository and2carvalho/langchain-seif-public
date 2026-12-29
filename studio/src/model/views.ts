import type { DescriptorView, ProjectDescriptor, ViewManifest } from '../api/types';

/** O `project.ref` das views é o que o servidor publica em `projeto.ref`; o Studio não o deriva do nome. */
export const projectRefOf = (descriptor: ProjectDescriptor): string => descriptor.projeto.ref;

export const VIEW_ID = /^[a-z0-9][a-z0-9.-]{0,63}$/;

/** Ponto de partida de uma view nova: um painel de texto. A validação é do designer e do servidor, não deste módulo. */
export function newViewTemplate(descriptor: ProjectDescriptor, id: string, title: string): ViewManifest {
  return {
    schema: 'seif.view.v1',
    id,
    version: 1,
    title,
    compat: { renderer: '1.0.0', components: { text: '1.0.0' } },
    project: { ref: projectRefOf(descriptor) },
    views: [{ id: 'principal', title: 'Principal', layout: { columns: 24, items: [{ panel: 'nota', col: 0, row: 0, width: 24, height: 4 }] } }],
    panels: [{ id: 'nota', title: 'Nota', component: 'text', version: '1.0.0', options: { content: 'Edite esta view no designer.' } }],
  };
}

export const pendingView = (view: DescriptorView, descriptor: ProjectDescriptor): boolean => descriptor.aceites.pendentes.includes(view.arquivo);

/** Escreve os arquivos do pacote numa pasta que o usuário escolheu (File System Access API). Nunca sobrescreve o que existe. */
export interface DirHandle {
  getDirectoryHandle(name: string, options?: { create?: boolean }): Promise<DirHandle>;
  getFileHandle(name: string, options?: { create?: boolean }): Promise<{ createWritable(): Promise<{ write(data: string): Promise<void>; close(): Promise<void> }> }>;
  values?: () => AsyncIterable<unknown>;
}

export async function writePackage(files: { caminho: string; conteudo: string }[], root: DirHandle): Promise<void> {
  if (root.values) {
    for await (const _entrada of root.values()) { void _entrada; throw new Error('A pasta escolhida não está vazia.'); }
  }
  for (const arquivo of files) {
    const partes = arquivo.caminho.split('/');
    if (partes.some((p) => p === '' || p === '.' || p === '..')) throw new Error(`caminho inválido no pacote: ${arquivo.caminho}`);
    let pasta = root;
    for (const parte of partes.slice(0, -1)) pasta = await pasta.getDirectoryHandle(parte, { create: true });
    const escrita = await (await pasta.getFileHandle(partes[partes.length - 1], { create: true })).createWritable();
    await escrita.write(arquivo.conteudo);
    await escrita.close();
  }
}
