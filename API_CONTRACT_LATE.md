# Contrato de API LATE ↔ Commercial Reasoner (engine)

**Data:** 2026-10-12
**Lado:** especificação escrita pelo LATE (consumidor). É o **gate bloqueante** da integração:
enquanto a engine não expuser este contrato, o módulo LATE não pode ser codado (plano-sobre-plano).
**Fonte de verdade:** a especificação completa vive no repositório privado do LATE; este documento é
o recorte do contrato que a engine precisa implementar.

Hoje a engine só fala **Telegram via Hermes**. Esta integração exige um **contrato HTTP estável**,
*request-response assíncrono* (o LATE chama; a engine responde por webhook). O LATE nunca bloqueia
thread esperando o LLM: ele pausa a conversa e retoma quando o callback chega.

---

## 1. Fluxo

```
LATE  ──POST /reason──►  engine        (LATE manda contexto + correlation_token; a run pausa)
LATE  ◄──POST webhook──  engine        (engine devolve resposta + metadados + echo do token)
```

- O LATE gera um `correlation_token` opaco por chamada e pausa a run aguardando o callback.
- A engine processa e chama o **webhook do LATE** com a resposta e o **echo do token**.
- O LATE casa o callback à run pelo token, aplica guardrails e entrega ao cliente.

---

## 2. Request — `POST /reason` (LATE → engine)

Antes do parse, a engine aceita no máximo 16 KiB em até 5 segundos e exige exatamente um
`Webhook-Signature: base64(hmac-sha256(rawBody, ingress-secret))`. A assinatura usa
os bytes crus recebidos. Corpo grande retorna 413 e o prazo excedido retorna 408.
Assinatura ausente, duplicada,
malformada ou inválida retorna 401; segredo de ingresso ausente retorna 503; JSON ou
schema inválido retorna 422. Nenhuma dessas respostas cria tarefa de background ou
callback. `LATE_ENGINE_INGRESS_SECRET` configura a chave ativa; durante rotação,
`LATE_ENGINE_INGRESS_SECRETS` é uma lista ordenada, separada por vírgula, das chaves
aceitas. O segredo de ingresso é exclusivo de LATE → engine e nunca é o segredo do
callback engine → LATE.

Corpo JSON:

| Campo | Tipo | Obrigatório | Nota |
|---|---|---|---|
| `correlation_token` | UUID string | sim | chave da run, ecoada no callback |
| `message` | string 1..4096 | sim | mensagem atual do cliente |
| `history` | até 20 `{ role: "user"\|"bot", text: string 1..1000 }` | não | contexto, nunca fonte de fato |
| `grounded_facts` | objeto fechado (ver abaixo) | não | fatos verdadeiros da conta+setor injetados por chamada |
| `playbook` | string UTF-8 até 2 KiB | não durante a transição | instruções da mesma configuração conta+setor; `""` suprime o playbook global |
| `rapport` | `null`, número finito ou objeto JSON | não | objeto até 2 KiB/profundidade 3 |
| `stage` | string 1..100 | sim | estágio de venda atual, ecoado sem validar a FSM |

> **Forma EXATA de `grounded_facts`:** a engine rejeita chaves desconhecidas e coerção de tipos.
> Enviar exatamente:
> ```json
> {
>   "prices": [{ "modality": "string", "value": 0.0, "description": "string (opcional)" }],
>   "other_numbers": [0.0]
> }
> ```
> `prices` e `other_numbers` aceitam no máximo 20 itens; `prices[].modality` é 1..80,
> `description` é opcional até 200, e todo número é finito entre 0 e 10.000.000.
> Booleano, string numérica, `null`, preço sem `value` e chave extra retornam 422.

**Regra de ouro (já implementada na engine):** a engine responde usando **só** `grounded_facts` +
o que o cliente disse. Nunca inventa número/preço/data. `history` é contexto conversacional, **não**
fonte de fato.
`playbook` orienta a abordagem comercial e não fornece preço, data, vaga ou condição.
`null`, tipo não string, UTF-8 inválido e mais de 2.048 bytes retornam 422 antes
de criar task. A ausência do campo ainda aceita o arquivo global para callers
antigos; o LATE novo sempre envia a chave, inclusive `""`.

---

## 3. Response — webhook (engine → LATE)

O provedor opera com orçamento cumulativo de 225 segundos, incluindo os retries.
A entrega do callback tem orçamento independente de 10 segundos. Selecionar
`COMMERCIAL_REASONER_LLM=llm` exige credencial e URL HTTPS válidas antes do
`202`. O modo omitido usa o stub determinístico para testes de contrato.

Corpo JSON. **Validação estrita no LATE ANTES de qualquer efeito** — campo faltando ou fora de
domínio = envelope rejeitado por inteiro + escalonamento humano (não é "categoria outro").

| Campo | Tipo | Obrigatório | Domínio / nota |
|---|---|---|---|
| `event_id` | string | sim | **globalmente único e PREFIXADO** `commercial-reasoner:<uuid>` (ver §4) |
| `timestamp` | string ISO-8601 | sim | assinado no HMAC; janela de replay do LATE = 5 min |
| `correlation_token` | string | sim | **echo** exato do token do request (§2) |
| `response_text` | string não vazia | sim | texto a enviar em `continue` ou `close`; mensagem neutra de handoff em `escalate` |
| `technique` | string (enum) | sim | `VOSS`\|`CHALLENGER`\|`CIALDINI`\|`SPIN` |
| `rapport` | objeto/número/`null` | sim (campo presente) | hoje: **echo** de `req.rapport` (lógica de atualização planejada, ainda não implementada); `null` é válido (sem rapport) |
| `stage` | string livre | sim | **echo** de `req.stage`; a engine não valida contra FSM - o LATE valida por IGUALDADE com o stage enviado |
| `bant` | objeto/`null` | sim (campo presente, valor nullable) | present-with-`null` quando ausente; a engine NÃO enforça a forma `{budget,authority,need,timeline}` 0-10 (dict livre) - o LATE valida a forma se precisar |
| `commitment_category` | enum/`null` | sim (campo presente) | `null`\|`preco`\|`prazo`\|`forma_pagamento`\|`desconto`\|`frete`\|`outro` (§5) |
| `outcome` | enum | sim | `continue`\|`close`\|`escalate` |

Grafia, obrigatoriedade, tipo e domínio de **cada** campo têm de ser fixados contra o envelope real
(a validação estrita do LATE rejeita o que divergir).

Em `escalate`, o consumidor encaminha a conversa à equipe humana sem enviar o
`response_text`. O desfecho vale também para callbacks de uma versão anterior
que contenham a resposta original. A engine emite a mensagem neutra após o gate,
inclusive se a geração falhou sem produzir texto utilizável.

> **Medido (`contract.py::ResponseEnvelope`):** a engine implementa o schema de forma mais PERMISSIVA
> que o ideal - `stage` string livre (echo), `rapport`/`bant`/`commitment_category` nullable e sempre
> presentes, forma de `bant` não enforçada. A validação estrita é responsabilidade do LATE (Fase 5):
> valida `stage` por igualdade com o request, tolera os campos present-with-`null`, e checa a forma de
> `bant` do seu lado.

---

## 4. Idempotência e assinatura (o que mais quebra)

- **`event_id` prefixado global.** O LATE deduplica callbacks num ledger de chave **GLOBAL**
  (compartilhado com webhooks de finanças/telefonia). Um id único só na origem da engine **colide** e
  o callback comercial volta como duplicata sem processar. Por isso o prefixo `commercial-reasoner:`.
- **`timestamp` assinado obrigatório.** O middleware do LATE rejeita (400) callback sem timestamp
  válido; janela de 5 min.
- **HMAC — regra de canonicalização (crítica).** A engine assina os **bytes crus (UTF-8) do corpo
  JSON** enviado; o LATE verifica sobre **o corpo cru recebido** (não sobre um `JSON.stringify`
  re-serializado). Sem essa regra explícita, diferenças de whitespace/ordem de chaves fazem TODO
  callback válido ser rejeitado com 401. Header: `x-webhook-signature: <base64(hmac-sha256(rawBody,
  secret))>`. Secret compartilhado via variável de ambiente (nunca hardcodado).
  *(Nota p/ o LATE: o verificador de assinatura deve computar o HMAC sobre o rawBody recebido, nunca
  sobre um JSON re-serializado.)*
- **Idempotência de v1.** O LATE pode re-enviar o mesmo request. A engine é
  deliberadamente stateless e *at-least-once*: ela pode repetir o reasoning e o
  callback. O `event_id` determinístico (uuid5 do `correlation_token`) e o ledger
  durável do LATE garantem que apenas uma transição/efeito seja aplicado na run.
  Não há store local nem lock distribuído na engine nesta versão.

---

## 5. Gate financeiro — quem faz o quê (evitar duplicação)

**Decisão do LATE:** o gate de aprovação humana para compromisso financeiro é **enforçado no LATE**,
não na engine. A engine **classifica**; o LATE **trava**.

- A engine devolve `commitment_category` estruturada (não infere do texto).
- O LATE, se a categoria ∈ conjunto-que-exige-aprovação (configurável por conta), **segura a resposta
  num estado não-despachável** até um humano aprovar — antes de enviar ao cliente.
- **Não construir um segundo gate humano dentro da engine** (o roadmap da engine previa um) — seria
  duplicação e dois donos do mesmo compromisso. A responsabilidade da engine é só **classificar com
  precisão**; classificar errado (`null`/`outro` quando havia compromisso) é o modo de falha a evitar
  (o LATE tem uma rede numérica de fail-safe, mas ela não pega "boleto"/"frete grátis"/"prazo 30 dias").

---

## 6. Grounding e memória — alinhamentos com o design LATE

- **Config por conta + SETOR, não só conta.** O `grounded_facts` do request vem escopado por
  `account_id` **e** `sector_id` da conversa. Um loader por conta apenas (`load_config_for_account`)
  vaza catálogo/preço de outro setor numa conta multi-setor. Escopar por conta+setor.
- **A fala do bot nunca é fonte de fato — nem por `prior_memory`, nem por `history`.** A engine já
  barra replay bruto via `prior_memory`; estender: no `history` do request, a `role: "bot"` é
  **contexto conversacional**, nunca verdade factual. Só `grounded_facts` (e o que o cliente disse)
  são autoritativos. Isso fecha o bug da Miah por completo (cotação alucinada não volta como fato nem
  pela história).

---

## 7. Gate de ativação

> **Status em 12 de outubro de 2026:** o contrato de entrada `/reason` já valida
> limite, HMAC sobre raw body e schema estrito antes da tarefa. A ativação permanece
> bloqueada até o LATE provisionar a chave de saída distinta, a borda privada e os
> testes ponta a ponta definidos na SPEC privada.

- [x] `POST /reason` e o webhook existem e trafegam o schema das §§2-3.
- [x] Entrada autenticada: limite de 16 KiB, HMAC base64 sobre raw body, schema estrito e rotação finita de chave.
- [x] `commitment_category` estruturada é emitida (não inferida do texto), confirmado com modelo real (Qwen).
- [x] `event_id` prefixado global + `timestamp` assinado + echo do `correlation_token` no callback.
- [ ] Um callback assinado real autentica pelo middleware do LATE na borda de DEV com as duas chaves de direção provisionadas.
- [x] Idempotência remota por `correlation_token`: a engine deriva `event_id` determinístico (uuid5 do token), o mesmo token produz o mesmo `event_id` (dedup de callback no ledger do consumidor). NOTA: é idempotência de CALLBACK, não de trabalho (a engine re-executa o reasoning no retry); o consumidor trata seu lado como at-least-once.

Enquanto estes itens não forem provados contra a engine REAL, o módulo LATE não abre — é o gate.

---

*Este documento é a fonte de verdade do CONTRATO entre os repos. O roadmap interno da engine
(`ROADMAP_NEXT_STEPS.md`) é ortogonal: loader de config, BANT e grounding prompt são melhorias da
engine; este contrato é o que o LATE precisa que a engine EXPONHA.*
