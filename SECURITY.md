# Política de segurança

## Como relatar

Não abra issue pública para vulnerabilidades. Use o relato privado do GitHub (**Security → Report a vulnerability**) neste repositório, com:

- a versão ou o commit;
- o passo a passo para reproduzir e o impacto esperado;
- se possível, um teste que falha.

Respondemos em até 7 dias com a avaliação inicial. Correções saem num commit e, quando couber, numa nota de versão; quem relatou é creditado se quiser.

## Escopo

Interessam em especial: tool executada sem liberação ou sem aprovação humana; texto (de tool, skill, contexto ou MCP de terceiro) que concede permissão; arquivo de segurança aplicado sem aceite local; release forjado aceito com `digest_esperado`; token de um papel aceito no lugar do outro; vazamento de segredo em auditoria, observabilidade ou release; fuga de caminho (`..`, symlink) em contexto, skills ou fluxos.

As garantias esperadas estão no [guia de segurança](docs/publico/seguranca.md).

## Fora do escopo

Configurações que o operador escolhe explicitamente (por exemplo, `confiar_no_digest_proprio=True`, `registrar_conteudo: true`, um binário na lista permitida que seja malicioso) e ataques que exigem acesso de escrita à máquina do operador.
