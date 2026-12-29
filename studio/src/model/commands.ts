/**
 * Comandos de CLI que o Studio mostra quando uma operação não tem superfície HTTP ou exige o operador local.
 * O Studio **nunca os executa**: aceitar arquivo de segurança, construir release e exportar para pasta são do operador no terminal.
 */

const aspas = (texto: string): string => `"${texto.replace(/(["\\$`])/g, '\\$1')}"`;

export const acceptCommand = (arquivo: string): string =>
  `langchain-seif projeto aceitar --arquivo ${arquivo.replace(/[^\w./-]/g, '')} --motivo ${aspas('<motivo da revisão>')}`;

export const acceptAllCommand = (): string => `langchain-seif projeto aceitar --motivo ${aspas('<motivo da revisão>')}`;

export const buildReleaseCommand = (equipeDbId: number): string => `langchain-seif release construir --equipe ${Math.trunc(equipeDbId)}`;

export const exportViewsCommand = (versao: number): string =>
  `langchain-seif projeto views exportar --saida <pasta nova> --versao ${Math.trunc(versao)}`;

export const diffCommand = (): string => 'langchain-seif projeto diff';

export const corsHint = (studioOrigin: string): string => `LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS='["${studioOrigin}"]' langchain-seif servir`;
