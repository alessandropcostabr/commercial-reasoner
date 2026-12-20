# Histórico de alterações

## Em revisão

- Conflito com o cadastro verificado (v1): uma mudança que contradiz ou apaga um dado `verified`
  (ex.: outro nome de tratamento) deixa de derrubar a proposta inteira. Só essa mudança cai; as
  demais mudanças e os fatos independentes do mesmo turno (ex.: objetivo) são mantidos, a ação é
  `hold` (sem convite nem nova sondagem, mesmo com a ficha completa) e a resposta termina com uma
  pergunta de catálogo sobre aquele campo ("Notei que o nome que você informou é diferente do que
  consta no cadastro, que continua valendo. Qual está correto?"), sem repetir nenhum dos valores.
  Evidência inválida em qualquer outra mudança continua rejeitando a proposta inteira.
- Modelo e esforço de raciocínio só para o revisor (revisão do rascunho e conferência
  de conflito de fontes): `LLM_REVIEW_MODEL` (padrão: `LLM_MODEL`) e
  `LLM_REVIEW_EFFORT` (`none`, `low` ou `medium`; padrão: ausente). Sem as variáveis, o
  payload não muda. Na OpenAI, com `low`/`medium` a revisão envia `reasoning_effort`, omite
  `temperature` e usa `max_completion_tokens=2048` (o raciocínio consome o limite). Effort
  em modelo sem esse perfil (ex.: `gpt-4.1*`) ou valor inválido recusa o serviço (503 +
  `llm_config_invalid`). Em host compatível o effort é ignorado com aviso.
- Resposta do revisor com `finish_reason=length` vira revisão indisponível (log
  `llm_review_truncated`), nunca aprovação nem reprovação.
- `llm_call` e `llm_provider_error` passam a registrar `role` (`review` ou `basic`) e `effort`.
- No endpoint direto da OpenAI, `gpt-6-luna` (e seus snapshots) envia
  `reasoning_effort: "none"`, como `gpt-5.4-mini`. `gpt-4.1*` continua sem esse
  campo. Provedores compatíveis (OpenRouter) não mudam.
- Resposta HTTP 4xx não transitória (400, 401, 403, 404) do provedor passa a gerar
  o log `llm_provider_error` (status, modelo, `error.type`, `code` e `param`). O
  turno continua escalando e a chamada não é repetida.
- Cada chamada bem-sucedida gera o log `llm_call` com modelo pedido e devolvido,
  `x-request-id`, `finish_reason` e `usage` (entrada, cache, saída, raciocínio).
  Campo ausente aparece como `None`. O contrato com o LATE não muda.
- Em recomendações de turma, a revisão confere a grade do curso e o horário
  declarado pelo cliente separadamente. Após um veto, o gerador recebe uma
  orientação mais curta para informar só o horário compatível. A nova proposta
  continua sujeita às verificações de conteúdo e preço.
- O estado comercial passa a exigir evidência de escolha na fala atual.
  A disponibilidade continua útil para recomendar horários. Perguntas e
  recomendações por si só deixam a escolha em aberto.
- Uma retratação explícita remove apenas a escolha vigente. A disponibilidade
  e as demais declarações continuam válidas. O cliente pode fazer uma nova
  escolha depois.
- A [correção de duração](https://github.com/alessandropcostabr/commercial-reasoner/pull/39)
  trata separadamente a falta de fonte e a revisão inconclusiva, sem reaproveitar
  afirmações recusadas.
