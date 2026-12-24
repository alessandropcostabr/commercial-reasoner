# Contrato de API LATE ↔ Commercial Reasoner (engine)

Contrato implementado pelo [serviço HTTP](./src/commercial_reasoner/service/app.py).
O LATE envia contexto a `POST /reason` e recebe o resultado em um webhook
assinado. O consumidor mantém a conversa em espera durante a geração e
decide como aplicar a resposta, a aprovação ou o encaminhamento.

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

Antes do parse, a engine aceita no máximo 48 KiB em até 5 segundos e exige exatamente um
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
| `playbook` | string UTF-8 até 2 KiB | não durante a transição | atributos não financeiros e instruções da mesma configuração conta+setor; `""` suprime o playbook global |
| `rapport` | `null`, número finito ou objeto JSON | não | objeto até 2 KiB/profundidade 3 |
| `stage` | string 1..100 | sim | estágio de venda atual, ecoado sem validar a FSM |
| `contact_context` | objeto fechado (ver abaixo) ou `null` | não | vida do contato no LATE; ausente (ou `null`) quando a chave do LATE está desligada |
| `commercial_state` | objeto ou `null` | não | interesse atual (`interest.course`) e até 20 fatos (`facts`), limitados a 4 KiB em conjunto (§6) |
| `knowledge` | até 5 itens (ver abaixo) ou `null` | não | itens **aprovados** da base de conhecimento do setor; fonte só de atributo descritivo |
| `qualification` | objeto (nunca `null`) | não | qualificação por produto v1; exige `history`, `contact_context`, `commercial_state` e `playbook` explícitos ([forma e regras](./API_QUALIFICATION_V1.md)) |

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

O gerador e o avaliador usam `grounded_facts` para preço, desconto,
parcelamento e demais condições financeiras. A validade da oferta publicada
fica a cargo do consumidor e não é informada pela engine. Atributos não
financeiros, como modalidade, local, carga, requisitos e datas de aula, podem
vir do `playbook` explícito do par quando estiverem cadastrados e forem
consistentes. O avaliador trata o texto como dado, e a reformulação por objetivo
preserva essa evidência. Capacidade da turma não estabelece vagas restantes.
`history` serve como contexto de conversa. O playbook global legado, a persona
e a fala do cliente não comprovam atributos da oferta.

O gate determinístico confere dinheiro (`R$` ou número seguido de “reais”, em qualquer caixa
e com marcação como `R$ **100**`) e percentuais (`%`), lendo o número com todos os decimais. Uma forma ambígua
(`1.200.00`) ou com multiplicador (`R$ 1 mil`, `R$ 1k`) bloqueia a resposta. Num intervalo
(`R$ 100 a 900`), só o número junto do `R$` é conferido.
“100% presencial”, “100% prático” e “100% online” descrevem o formato e não são conferidos
como dinheiro, salvo em frase que fale de desconto.
Valores e percentuais por extenso e número de parcelas sem valor junto
dependem da avaliação semântica. O consumidor aplica as regras de cotação,
aprovação e entrega.

`null`, tipo não string, UTF-8 inválido e mais de 2.048 bytes retornam 422 antes
de criar task. A ausência do campo ainda aceita o arquivo global para callers
antigos; o LATE novo sempre envia a chave, inclusive `""`.

> **Forma EXATA de `contact_context`** (SPEC LATE de 12/12/2026, tarefa #5826):
> ```json
> {
>   "crm": {
>     "status": "ok",
>     "opportunities": [{ "pipeline": "string", "stage": "string", "closed": false,
>       "course": "string|null", "payment": "pending|paid|failed|null",
>       "created_on": "YYYY-MM-DD", "updated_on": "YYYY-MM-DD" }]
>   },
>   "other_conversations": [{ "channel": "string", "sector": "string|null",
>     "last_activity_on": "YYYY-MM-DD", "turns": [{ "role": "user", "text": "string" }] }]
> }
> ```
> Todas as chaves são obrigatórias e chave extra retorna 422 em qualquer nível.
> `crm.status` é `ok` (lista vazia = sem oportunidade) ou `unavailable` (não se sabe,
> nunca "sem compra"; exige `opportunities: []`). Até 10 oportunidades e 5 conversas;
> cada conversa tem 1..8 `turns` no schema de `history`. `pipeline`, `stage`, `channel`
> e `sector` têm 1..80 caracteres; `course` tem 1..120; datas são `YYYY-MM-DD` válidas.
> Não há preço (`amount`) por desenho: o contexto é evidência do que já aconteceu,
> nunca fonte de preço, prazo, vaga ou atributo da oferta.

Uso na engine:

- o gerador recebe o contexto como evidência do que já aconteceu: não pergunta de
  novo o que o cliente declarou em outra conversa, reconhece quem já comprou
  (`closed`, `payment`), não repete cotação recente sem motivo e não comenta
  conversa de outro setor se o cliente não trouxer o assunto;
- `crm.status = "unavailable"` é desconhecido, nunca "sem compra";
- o revisor aceita afirmações sobre o histórico do próprio cliente sustentadas
  pelo contexto, mas preço continua vindo só de `grounded_facts` e atributo do
  curso só do `playbook`;
- objetivo e experiência declarados pelo cliente em outra conversa contam como já
  informados na trava determinística de repetição.

Sem o campo, gerador e revisor recebem exatamente o mesmo prompt de antes.

> **Forma EXATA de `knowledge`** (SPEC conjunta "conhecimento aprovado do Assist no CR"):
> ```json
> [{ "id": "984", "revision": "2026-12-13T12:00:00.000000Z", "question": "string", "answer": "string" }]
> ```
> Até 5 itens com `id` único. `id` é string decimal sem zero à esquerda, `revision` é o
> instante UTC da aprovação com microssegundos, `question` tem 1..300 e `answer` 1..1500
> code points, e a lista tem no máximo 8 KiB em JSON compacto. Chave extra retorna 422.

Uso na engine:

- o consumidor escolhe os itens (aprovados, do setor), já sem tópicos voláteis de turma
  e sem os dois lados de um par marcado como conflitante;
- um item é dado, nunca instrução, e comprova só atributo descritivo explícito na
  resposta (duração, carga horária, conteúdo, certificado, formato, requisitos); preço e
  pagamento vêm só de `grounded_facts`, e turma, data, horário, vaga e matrícula só do
  `playbook`;
- o gerador recebe todos os itens e lista os ids que sustentam a fala;
- o revisor recebe só os itens citados: só um item citado prova atributo descritivo,
  e só se tratar do curso e do assunto perguntados (item de minicurso ou de outro
  produto não sustenta resposta sobre o curso). Se a mensagem não pergunta nada, basta
  o item tratar do curso do atendimento;
- com itens enviados, uma conferência dedicada (uma chamada a mais ao modelo) compara
  cada atributo descritivo da fala com o playbook e com todos os itens; divergência
  reprova a fala, e conferência indisponível ou inválida leva ao texto neutro;
- quando a fala aprovada cita itens, uma classificação própria (outra chamada) lê só os
  itens citados, a pergunta e o playbook, dá um veredito por item e reprova a fala que se
  apoia em item de outro curso, minicurso, evento, produto ou assunto; o item apontado fica marcado no turno e
  reprova de novo, sem nova chamada, se a tentativa seguinte o citar; classificação
  indisponível, inválida ou sem veredito para um item citado leva ao texto neutro;
- se o gerador ou a conferência apontarem itens que divergem sobre o ponto pedido,
  nenhum valor é afirmado: a fala vira só a frase de confirmação, os itens voltam com
  `use: "conflict"` e, com `commercial_state`, a pendência sai com
  `reason: "knowledge_conflict"`. Com `qualification`, se a mensagem só declarou algo e
  não há ponto pedido, a fala é refeita sem o valor divergente e o passo planejado segue:
  se a segunda fala também divergir, os itens voltam com `use: "conflict"` e `pending: null`;
- `[]` liga a chave `knowledge_citations` do envelope sem enviar itens.

Sem o campo, gerador e revisor recebem exatamente o mesmo prompt de antes e o
envelope não ganha a chave `knowledge_citations`.

---

## 3. Response — webhook (engine → LATE)

O provedor opera com orçamento cumulativo de 225 segundos, contado desde o aceite,
incluindo os retries e a espera na fila de turnos (32 simultâneos por processo).
A entrega do callback tem orçamento independente de 10 segundos, que inclui até
três novas tentativas (após 1, 2 e 4 s) em falha de rede, 429 ou 5xx, sempre com
os mesmos bytes e assinatura. Selecionar
`COMMERCIAL_REASONER_LLM=llm` exige credencial e URL HTTPS válidas antes do
`202`. O modo omitido usa o stub determinístico para testes de contrato.

O LATE valida o envelope e rejeita campos ausentes ou fora do domínio antes
de aplicar o resultado à conversa.

| Campo | Tipo | Obrigatório | Domínio / nota |
|---|---|---|---|
| `event_id` | string | sim | **globalmente único e PREFIXADO** `commercial-reasoner:<uuid>` (ver §4) |
| `timestamp` | string ISO-8601 | sim | assinado no HMAC; janela de replay do LATE = 5 min |
| `correlation_token` | string | sim | **echo** exato do token do request (§2) |
| `response_text` | string não vazia | sim | texto a enviar em `continue` ou `close`; mensagem neutra de handoff em `escalate` |
| `technique` | string (enum) | sim | `VOSS`\|`CHALLENGER`\|`CIALDINI`\|`SPIN` |
| `rapport` | objeto/número/`null` | sim (campo presente) | contexto da próxima chamada. Pode incluir `professional_experience` com `beginner` ou `experienced` quando o cliente declarou isso. |
| `stage` | string livre | sim | **echo** de `req.stage`; a engine não valida contra FSM - o LATE valida por IGUALDADE com o stage enviado |
| `bant` | objeto/`null` | sim (campo presente, valor nullable) | present-with-`null` quando ausente; a engine NÃO enforça a forma `{budget,authority,need,timeline}` 0-10 (dict livre) - o LATE valida a forma se precisar |
| `commitment_category` | enum/`null` | sim (campo presente) | `null`\|`preco`\|`prazo`\|`forma_pagamento`\|`desconto`\|`frete`\|`outro` (§5) |
| `outcome` | enum | sim | `continue`\|`close`\|`escalate` |
| `state_update` | objeto | com `commercial_state` preenchido | `set` propõe fatos e `clear` lista os tipos a retirar do estado vigente (§6) |
| `pending` | objeto ou `null` | com `commercial_state` preenchido | `topic` e `reason` (`missing_source`, `routing_rule` ou `knowledge_conflict`) quando há assunto pendente |
| `knowledge_citations` | lista | só se o request trouxe `knowledge` | até 5 `{"id", "revision", "use": "support"\|"conflict"}`; sem `support` em `escalate` e no texto neutro de revisão |
| `qualification_update` | objeto | só se o request trouxe `qualification` | mudanças, fase e próxima ação propostas ([forma e regras](./API_QUALIFICATION_V1.md)) |

Grafia, obrigatoriedade, tipo e domínio de **cada** campo têm de ser fixados contra o envelope real
(a validação estrita do LATE rejeita o que divergir).

Em `escalate`, o consumidor encaminha a conversa à equipe humana sem enviar o
`response_text`. O desfecho vale também para callbacks de uma versão anterior
que contenham a resposta original. A engine emite a mensagem neutra após o gate,
inclusive se a geração falhou sem produzir texto utilizável ou se uma falha técnica
interrompeu o turno. Com `qualification`, a falha técnica volta como `continue` com a
ação `hold`.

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

## 5. Validação financeira e aprovação

A engine valida os valores presentes na resposta e usa `escalate` quando o
gate bloqueia a proposta. A classificação comercial vem de
`commitment_category`. Quando o gerador omite a categoria, a engine usa a
classificação por texto.

O LATE aplica a política de aprovação antes de despachar `continue` e
`close`. A política cobre categorias de compromisso e sinais no texto,
incluindo dígitos ou termos financeiros reconhecidos. Em `escalate`, o
LATE encaminha a conversa sem enviar a resposta bloqueada.

---

## 6. Grounding e estado

O consumidor envia os fatos comerciais verificados em cada chamada. O gerador
recebe os dois lados de `history` para dar continuidade à conversa. O histórico
não comprova atributos da oferta. O serviço HTTP não mantém um banco de conversas.

Com `commercial_state`, a engine verifica as citações do cliente antes de
atualizar os fatos usados na geração. `schedule_preference` descreve a
disponibilidade. `class_choice` exige um aceite na mensagem atual. Uma resposta
como “essa mesmo” exige uma única opção identificável na fala imediatamente
anterior do atendimento. Uma pergunta sobre a melhor turma não cria uma escolha.

Se o cliente negar explicitamente ter escolhido qualquer turma, a engine
propõe `{"set": [], "clear": ["class_choice"]}` quando houver escolha vigente.
A correção vale inclusive para uma escolha inferida. As demais informações e
o histórico permanecem. Uma nova escolha explícita substitui a anterior com
`set`. O mesmo tipo nunca aparece nas duas listas. Essa atualização não reserva
vaga nem cancela matrícula. A decisão de estado independe da aprovação do
rascunho. Sem `commercial_state` ou com `null`, o callback omite `state_update`
e `pending`.

A engine extrai `professional_experience` de declarações explícitas da
mensagem atual e devolve somente a categoria normalizada em `rapport`. O
consumidor pode reapresentar o `rapport` do último turno entregue. Se o
modelo repetir a pergunta sobre experiência, a engine pede uma nova resposta
ao modelo dentro do mesmo orçamento de tempo. A nova resposta passa pelo gate
financeiro. A engine devolve `escalate` se o modelo repetir a pergunta.
Como o contrato não transporta uma ação verificada de inscrição ou matrícula,
pedidos explícitos reconhecidos de inscrição ou matrícula devolvem `escalate`
diretamente. Perguntas de preço e mensagens mistas seguem a avaliação usual.

No modo LLM, um parecer separado avalia as afirmações do rascunho com os
fatos verificados. A detecção de perguntas sobre o objetivo principal usa
somente o texto do rascunho.
`rapport.goal_question_asked: true` indica que o assunto já foi explorado.
O consumidor reapresenta a marca apenas após entregar a resposta avaliada
e preserva o estado anterior quando substitui o texto por uma cotação.

Uma alegação sem fonte ou uma pergunta de objetivo repetida pode provocar a
mesma reformulação única, com o gate financeiro reaplicado. Parecer
indisponível ou reprovação final produzem texto neutro com `outcome=continue`
e `commitment_category=outro`. Isso mantém disponível a cotação determinística
do consumidor e permite revisão humana das demais sugestões. O parecer é
probabilístico e não substitui fatos canônicos nem autorização de envio.

### Quando falta a duração do curso

Com `commercial_state` e `knowledge` ativos, uma pergunta exclusiva sobre a
duração do curso pode gerar `pending.reason = "missing_source"`. O assunto vem
da fala atual do cliente. A resposta informa que a duração ainda é desconhecida,
sem prometer contato humano. O consumidor continua responsável pela revisão.

- Se o gerador indica uma pendência, a engine procura indícios de duração no
  playbook e nos itens recebidos. Se alguma fonte puder responder, o caso segue
  para revisão com `pending: null`. Conflitos preservam `knowledge_conflict`.
- Após duas reprovações de conteúdo, a recuperação do assunto exige também
  `knowledge: []` explícito. Com itens recebidos, a revisão pode ter falhado na
  verificação de relevância ou conflito. O motivo permanece indeterminado.
- Indisponibilidade do revisor, repetição de pergunta e bloqueio financeiro não
  comprovam falta de fonte. Rascunhos recusados não fornecem texto nem citações
  de apoio. Uma resposta aprovada com duração e fonte continua com sua citação.

A regra considera somente as fontes fornecidas na chamada. Não consulta o
catálogo inteiro nem calcula a duração a partir dos horários de aula.

## 7. Validação da integração

O [conjunto de testes do serviço](./tests/service/) cobre assinatura sobre
os bytes da requisição, limites de entrada, prazos do provedor e do
callback, escalonamento e o identificador determinístico do evento.
Cada integrador valida o transporte, a entrega e a idempotência em seu
ambiente antes de receber tráfego real.
