# Proposta de API • Qualificação por produto v1

18/12/2026 · [Issue #41](https://github.com/alessandropcostabr/commercial-reasoner/issues/41) · Para revisão

O [contrato HTTP vigente](./API_CONTRACT_LATE.md) continua valendo. Em
`c731fb7`, o serviço recusa a nova chave. Os exemplos abaixo são fragmentos
de uma extensão **proposta**, com dados fictícios. Só habilitar após
implementação e testes dos dois lados.

## 1. Quem decide

O integrador publica uma política por produto, identifica a pessoa atendida
e envia apenas o recorte aplicável à conversa. A engine, sem armazenamento
entre chamadas, propõe fatos, fase e uma próxima ação. O integrador confere
a proposta, recalcula a fase e controla entrega e transferência. Uma ficha
completa pode continuar em pesquisa. A etapa `stage` é sempre o eco
do pedido. BANT, técnica, rapport e quantidade de turnos não liberam venda.

| Papel configurável | Meta do turno | Saída verificável |
| --- | --- | --- |
| `asr` | Acolher e responder à dúvida inicial | Produto ativo identificado pelo integrador |
| `sdr` | Esclarecer para quem é, objetivo e compatibilidade | Evidências dos campos aplicáveis e intenção atual |
| `closer` | Oferecer um próximo passo pertinente e tratar objeções | Aceite explícito do próximo passo ou pausa |
| `handoff` | Preparar a passagem solicitada | Somente o integrador confirma execução, matrícula ou conversão |

As fases organizam decisões internas. O cliente pode informar dados fora
de ordem, corrigir uma resposta ou pedir ajuda em qualquer momento.

### Progresso por evidências

O modelo de jogo é interno. A cada turno, reconstruir o estado com as
evidências vigentes do mesmo produto e beneficiário. A IA interpreta a
fala e propõe operações. Código valida origem, escopo e regras de avanço.
O integrador guarda a sequência de correções e recibos. A engine recebe
apenas a projeção necessária ao turno.

Exibir ao operador a fração de obrigatórios aplicáveis confirmados.
Contar cada id uma vez, inclusive uma resposta negativa válida como
`age_eligible=false`. Uma condição ainda indeterminada fica visível à
parte e impede o fechamento. Se mudar o conjunto aplicável, a revisão ou
o beneficiário, estabelecer nova base de comparação.

Repetir um fato mantém a cobertura. Uma correção pode manter a fração e
mudar a recomendação. Retirar um fato reabre a lacuna sem restaurar valores
antigos. Responder a uma dúvida também pode ajudar o cliente com a mesma
cobertura. Avaliar separadamente compatibilidade, intenção e atendimento
do pedido. A v1 dispensa pesos, notas por mensagem e estimativas de compra.

## 2. Entrada opcional de POST /reason

Sem `qualification`, preservar integralmente o comportamento atual e omitir
`qualification_update`. Com a chave, exigir objeto v1 e `commercial_state`
não nulo com `interest.course` válido. Exigir ainda `history` e
`contact_context` explícitos, com CRM e `other_conversations` na forma do
contrato HTTP. Até seis falas anteriores somando as duas origens. Exigir
`playbook` explícito do produto, aceitando string vazia para suprimir o
arquivo global. O integrador só envia a chave se ambas
as pontas aceitarem v1. Presença inválida, inclusive `null`, dá 422 antes
de criar tarefa. Permanecem assinatura, token, limites e prazos do HTTP.

Exemplo parcial de um produto fictício sem requisito de idade. O integrador
comprovou o envio da pergunta sobre quem vai estudar. O foco continua
disponível mesmo sem o texto anterior em `history`.

```json
{
  "message": "É para minha filha. Ela quer trabalhar em uma oficina.",
  "stage": "qualificacao",
  "history": [],
  "playbook": "O curso oferece aulas aos sábados de manhã.",
  "contact_context": {"crm": {"status": "unavailable", "opportunities": []}, "other_conversations": []},
  "commercial_state": {"interest": {"course": "Curso Oficina Azul"}, "facts": []},
  "qualification": {
    "version": 1,
    "product": "oficina-azul",
    "revision": "r7",
    "scope": "s1",
    "snapshot": "v3",
    "phases": [
      {"id": "entrada", "role": "asr"},
      {"id": "identificar", "role": "sdr"},
      {"id": "descobrir", "role": "sdr"},
      {"id": "compatibilidade", "role": "sdr"},
      {"id": "proposta", "role": "closer"},
      {"id": "passagem", "role": "handoff"}
    ],
    "fields": [
      {"id": "beneficiary", "phase": "identificar", "required": true},
      {"id": "contact_name", "phase": "identificar", "required": true},
      {"id": "student_name", "phase": "identificar", "required": false, "when": {"field": "beneficiary", "equals": "other"}},
      {"id": "goal", "phase": "descobrir", "required": true},
      {"id": "experience", "phase": "descobrir", "required": false},
      {"id": "schedule_preference", "phase": "compatibilidade", "required": true},
      {"id": "intent", "phase": "compatibilidade", "required": true}
    ],
    "known": [{"id": "contact_name", "value": "Lia", "source": "verified"}],
    "asked": ["beneficiary"],
    "focus": "beneficiary",
    "declined": [],
    "fit": "unknown"
  }
}
```

### Forma fechada e limites propostos

Todas as chaves exibidas no bloco são obrigatórias, exceto `when`.
Rejeitar chaves extras, duplicadas no JSON, coerção, referências ausentes,
ciclos, strings vazias ou só com espaços e valores fora da lista. Tamanhos
de texto em pontos de código. Limitar cada bloco da extensão a 8 KiB em
JSON compacto UTF-8, sem elevar o teto de 48 KiB do pedido. `version`
é o inteiro 1. `product` segue `^[a-z0-9][a-z0-9-]{0,63}$`.
`revision` identifica a política publicada, `scope` o vínculo opaco com
um interesse e beneficiário e `snapshot` a versão da ficha antes do turno.
Esses três são strings `^[A-Za-z0-9_-]{1,64}$`, sem dados de identificação.
Não conferem autoridade ao chamador.

- `phases` ordena 4 a 8 fases com id único `^[a-z][a-z0-9_]{0,31}$`.
  Uma `asr`, uma a cinco `sdr`, uma `closer`, uma `handoff`, nessa ordem.
  A ordem e a composição das fases SDR variam por produto. Cada SDR recebe
  ao menos um campo. Os outros papéis têm as condições de saída da seção 1.
- `fields` ordena de 2 a 9 campos únicos do catálogo abaixo. Cada `phase`
  aponta para uma SDR. `required` é booleano. `beneficiary` e `intent`
  são obrigatórios e incondicionais, respectivamente primeiro e último
  na ordem SDR. Só se admite `when` com `field=beneficiary` e
  `equals=self` ou `other`. Sem beneficiário definido a condição aguarda.
  Se for falsa, excluir o campo das perguntas e contagens. Não aceitar
  condições em código livre, instruções, perguntas arbitrárias ou URLs.
- `known` inclui só os valores atuais dos campos próprios da extensão,
  no máximo um por id configurado e aplicável. `source` é `customer`
  (declaração explícita) ou `verified` (cadastro verificado pelo integrador).
  Intenção e identidade do beneficiário exigem declaração do interlocutor.
  Valores, rótulos e histórico são dados, nunca instruções ou prova da oferta.
- `asked` e `declined` são listas sem duplicatas de ids aplicáveis. Cada
  lista e `known` têm até o número de campos configurados. `asked` registra
  perguntas efetivamente enviadas sem resposta conclusiva. `declined` registra
  recusa explícita. As duas listas e os valores confirmados são disjuntos.
  Resposta posterior remove a marca. Silêncio não é recusa. Em v1 essas
  marcas e o estado confirmado prevalecem inclusive quando vazios.
  Conferir disjunção também com fatos comerciais confirmados para o campo.
  Não deixar inferência, escolha, histórico ou `rapport` bloquear pergunta
  válida ou repor dado retirado. Restringir
  histórico, rapport e contexto anterior ao mesmo beneficiário e produto.
- `focus` é obrigatório. Aceitar `null` sem sondagem ativa ou uma string
  com o id de um obrigatório aplicável em `asked`. Rejeitar ausência,
  lista, id desconhecido, opcional ou fora de `asked`. A ordem de `asked`
  não define o foco. O integrador associa o id ao comprovante de saída na
  conversa, no escopo e na revisão. O `snapshot` atual pode preservar o
  foco aberto em versão anterior quando outro dado muda. A referência
  ao comprovante original fica local. O callback não escreve `focus`.
- `fit` assume `unknown`, `pass` ou `fail`. O integrador calcula a
  compatibilidade com requisitos e opções publicados, incluindo requisitos
  etários e horários quando aplicáveis. Sem requisito adicional, usa `pass`.
  Um impedimento comprovado prevalece sobre outra regra desconhecida.
  Fora disso, dúvida ou falta de fonte deixa `unknown`. A política sem
  requisito de idade ou horário conserva `pass` ao identificar pela
  primeira vez o beneficiário. Quando tiver requisito, invalidar o
  resultado anterior ao definir o beneficiário ou mudar um dado ligado
  à regra (idade, elegibilidade, disponibilidade, escolha ou restrição).
  Nesse turno não propor `offer`. Com impedimento comprovado ainda válido,
  usar `hold` sem sondagem, ressalvadas as prioridades da seção 4.
  Considerar requisitos da API os campos etários aplicáveis e
  `schedule_preference` quando obrigatório. Requisito desconhecido
  jamais equivale a `pass`.
  O integrador recalcula antes de gravar o progresso e envia o novo valor
  na próxima chamada.

| Id | Domínio e única origem no pedido |
| --- | --- |
| `contact_name` | Nome de tratamento do interlocutor, texto 1..80 em `known` |
| `beneficiary` | `self` ou `other` em `known`. Falar pelo aluno não implica pagar |
| `student_name` | Texto 1..80 em `known`, somente com condição `other` |
| `age_eligible` | Booleano em `known`, atendimento ao mínimo publicado pelo produto |
| `student_age` | Inteiro de 0 a 120 em `known`, só se houver necessidade justificada |
| `payer` | `contact`, `student` ou `third_party` em `known`, apenas se relevante |
| `goal`, `experience`, `schedule_preference` | Respectivos fatos em `commercial_state.facts`, nunca duplicados em `known` |
| `intent` | `research`, `considering` ou `advance` em `known`. Só o último autoriza propor fechamento |

Configurar no máximo uma das duas opções etárias, sempre com
`required=true` quando aplicável. Rejeitar idade opcional para que um
dado voluntário não bloqueie o avanço. Preferir a confirmação
do requisito pela pessoa, sem coletar data de nascimento. A engine nunca
deduz o mínimo por conta própria. Se a pessoa informar a idade, só converter
em elegibilidade mediante regra explícita em fonte aprovada, também
verificável pelo integrador. Sem essa prova, não afirmar um mínimo nem
preencher elegibilidade. Se for o único impedimento, usar `hold`.
Dados pessoais fora da finalidade ficam fora da ficha. Uma nova categoria
de campo exige outra versão do contrato. A inclusão, ordem, exigência e
condição dos campos do catálogo não exigem alteração no motor.

## 3. Saída e evidência

O exemplo responde ao turno da seção 2. Os elementos abaixo integram o
callback normal. O vínculo declarado encerra o foco em `beneficiary`.
O objetivo é espontâneo. São três dos cinco obrigatórios confirmados.
Até a prova de envio da nova pergunta, o próximo foco permanece nulo.

```json
{
  "stage": "qualificacao",
  "outcome": "continue",
  "response_text": "Entendi, Lia. Em que horário sua filha pode estudar?",
  "state_update": {
    "set": [{"kind": "goal", "value": "trabalhar em uma oficina", "source": "customer", "evidence": {"where": "current_conversation", "quote": "Ela quer trabalhar em uma oficina.", "on": "2026-12-18"}}],
    "clear": []
  },
  "pending": null,
  "qualification_update": {
    "version": 1,
    "product": "oficina-azul",
    "revision": "r7",
    "scope": "s1",
    "snapshot": "v3",
    "changes": [{"id": "beneficiary", "op": "set", "value": "other", "quote": "É para minha filha."}],
    "phase": "compatibilidade",
    "action": "ask",
    "target": "schedule_preference"
  }
}
```

Exigir a extensão em todo callback de pedido v1, inclusive após falha de
geração. Copiar os cinco identificadores exatamente. `changes` é uma lista
com no máximo uma alteração por id configurado e aplicável após as
declarações do turno, limitada ao tamanho de `fields`. `set` exige as quatro chaves do
exemplo. `clear` (retratação) e `decline` (recusa) exigem `id,op,quote`,
sem `value`. `decline` só cabe em lacuna e substitui `asked`.
A operação `reopen`, também sem valor e com as mesmas três chaves,
só retira marca de pergunta ou recusa se o interlocutor pedir
expressamente a retomada daquele assunto, sem preencher o campo.
A citação de 1..300 caracteres
deve ser trecho literal da mensagem atual, atribuído à pessoa certa e
sustentar o valor ou operação. Pergunta, hipótese, fala do atendente,
tentativa rejeitada e inferência não confirmam dado. O integrador valida
forma, escopo e evidência contra o pedido persistido. Se o significado for
ambíguo, não aceitar como confirmado. Conflito com cadastro verificado
exige esclarecimento, sem alteração no cadastro de origem.

Os três campos vindos de `commercial_state` usam somente `state_update`
para valores e remoções. Projetar e escrever esses três tipos somente
se configurados e aplicáveis. Para eles, `changes` só admite `decline` e `reopen`.
Nesta modalidade, uma remoção em `state_update.clear` exige também
verificar a retratação diretamente em `message` do pedido persistido.
O integrador recusa remoção duvidosa. `clear` continua lista de nomes.
Não aceitar operações concorrentes sobre o mesmo id. Os demais fatos
comerciais (restrições, objeções e escolha) permanecem no mesmo contrato,
sempre restritos ao beneficiário. Em v1 toda nova escrita de fato
exige evidência da mensagem atual. Não recuperar do histórico ou citar
dados alheios ao campo. Em `commercial_state` só conta a fonte
`customer` com declaração atual ou já validada. Em `known` também vale
`verified` nos campos permitidos. Recomendação não é escolha.
A retratação de uma escolha não apaga a disponibilidade ou a matrícula.

### Uma pergunta em foco

Somente a entrega comprovada do texto final de `ask` abre o foco e inclui
o alvo em `asked`, uma única vez. Enquanto o foco estiver aberto, responder
às dúvidas sem repetir a pergunta ou iniciar outra sondagem. Extração,
geração e revisão recebem o mesmo foco e os mesmos dados aplicáveis.
Se a pessoa interrompe para perguntar a duração e depois diz “À noite”,
a declaração pode preencher o horário. Conservar como evidência só o
trecho atual. Aceitar também outras declarações espontâneas no mesmo turno.

Aplicar a resposta, recusa ou reabertura explícita do campo antes de
decidir o próximo passo. Retirar o alvo de `asked` e encerrar o foco.
Pausa de pesquisa, impedimento comprovado, troca de conversa ou revisão,
desambiguação, encerramento e passagem encerram o foco sem simular resposta.
Preservar o bloqueio de repetição na ficha de origem enquanto aplicável.
Uma dúvida factual isolada preserva o foco. Toda mudança efetiva de foco
ou marcas renova `snapshot`. Recibo antigo não reativa pergunta superada.

Formular a sondagem para obter uma declaração, como “Em que período você
pode estudar?”. Um “sim” ou “não” isolado é insuficiente para preencher
campo, escolher turma ou confirmar matrícula. Quando a resposta for
inconclusiva e dirigida à sondagem em foco,
orientar sobre o dado que faltou sem insistir (`hold`). Encerrar o foco
mantendo o id em `asked` até declaração espontânea ou reabertura explícita.

Um “sim” pode autorizar apenas uma resposta informativa se o **último
elemento** de `history` tiver `role=bot` e contiver o convite inequívoco
entregue na mesma conversa, íntegro e imediatamente anterior. O integrador
garante a sequência antes de filtrar, omitir ou cortar falas. Sem prova,
excluir o contexto que criaria falsa adjacência. Não buscar o último bot
ignorando mensagens intermediárias. O convite informativo não é `ask`.

Convite reconhecido por regra fixa: oferta de informar, enviar ou receber os
valores, preço ou investimento, como última frase do último item do bot e sem
outra pergunta antes. Um “sim” isolado depois dele, sem foco aberto e sem
outro impedimento, responde com os valores publicados (`answer`), mesmo que a
extração diga `inconclusive`: o gerador recebe a instrução e, sem rascunho
aprovado, sai um texto fixo com os preços à vista de `grounded_facts`. Sem
preço à vista publicado, o convite não é reconhecido e o turno fica em `hold`.
Nunca grava intenção, pagador ou turma.

Sem rascunho publicável (vetado, vazio, sem revisão ou geração quebrada), o
passo que tem frase própria do motor (`ask`, `offer`, `pause`, convite de preço
e `hold` que não bloqueia nada) entrega só essa frase quando a fala apenas
declarou algo, sem "?", sem pendência real nem conflito. Pergunta sem resposta,
`hold` que bloqueia algo e encaminhamento deliberado seguem como antes.

Quando há item perguntado ainda sem resposta e a primeira extração não diz nada
sobre ele, uma segunda extração dirigida olha só esse item e a mesma fala
(responde, recusa ou não trata). O resultado passa pelas mesmas validações de
citação literal e pela conferência independente; reprovado, sai sem efeito e sem
segurar o turno. Falha ou "não trata" mantêm a primeira extração. Não dispara
para resposta curta ou hesitante ("Sim", "Talvez"), fala só com pergunta ou item
já tratado, e itens de idade só podem ser recusados por ela, nunca respondidos.

Fala que só declara querer avançar (sem "?", um único `intent=advance` aprovado
pela conferência com citação literal curta, resto da fala de até duas palavras,
sem negação, condição ou contraste) é `discovery` mesmo que a extração a tenha
rotulado `factual`. Nenhum veredito da conferência é alterado.

## 4. Decisão em cada turno

1. Priorizar pedido humano. Seguir o contrato vigente para matrícula direta,
   pedido misto, preço, segurança e encaminhamento. Uma pergunta de valor
   não comprova intenção de compra. Responder primeiro com fontes válidas.
2. Resolver o beneficiário. O integrador isola a ficha antes da chamada.
   Uma ficha nova pode receber vários dados juntos. Em dúvida de identidade,
   troca de pessoa em ficha conhecida ou referência a dois alunos, usar
   `clarify` sem misturar dados, sem repetir dados da pessoa anterior e sem
   alterações nos dois blocos de atualização. O recibo de `clarify` é
   separado, fora de `asked` e da ficha anterior. O integrador
   aguarda uma nova mensagem para identificar ou abrir o novo escopo.
   Não repetir a entrada anterior. Na ficha inicial sem sinal de
   ambiguidade, usar `ask` para a lacuna normal.
3. Aplicar declarações explícitas do turno antes de gerar e revisar. Ambos
   recebem a mesma visão restrita. Corrigir substitui, retirar torna ausente.
   Histórico antigo, mesmo retomado, não ressuscita uma resposta.
4. A fase proposta é a primeira SDR com obrigatório aplicável sem
   confirmação ou condição pendente. Com todos preenchidos, permanecer na
   última SDR enquanto faltar compatibilidade ou intenção de avançar.
   Ir a `closer` somente com todos confirmados, `fit=pass`
   e `intent=advance`. Mesmo nessa fase, conferir se cabe convite agora.
   Se `fit` for invalidado, permanecer na SDR e
   aguardar a decisão atualizada, sem mensagem adicional automática.
   Pedido explícito de encaminhamento com `outcome=escalate` usa a última
   fase. Ação de segurança que exige `escalate` também interrompe a coleta.
5. Decidir se uma pergunta ajuda agora pela regra abaixo. `phase` indica
   o primeiro requisito em aberto quando houver lacuna. `target` pode
   pertencer a outra SDR. Uma resposta sem pergunta é válida.
6. Validar o texto final depois de revisão, preservando controles financeiros,
   citações e pendências. Proposta rejeitada não marca pergunta enviada.
   Manter os dados independentes que o cliente declarou: cada item da
   extração é validado sozinho e o item inválido sai sem derrubar os demais
   (um `decline`, `reopen` ou `clear` inválido mantém os outros itens, mas o
   turno fica em `hold`). Só beneficiário inválido ou duplicado, resposta
   ilegível e estouro de limite recusam a fala inteira. Se a extensão
   não puder ser calculada, devolver `action=hold`, sem alterações incertas
   ou pergunta, na primeira SDR se a fase for indeterminável. Se a saída
   exceder o orçamento, devolver `changes: []` e `state_update` vazio,
   sem truncar evidência. Recalcular a fase sem os dados descartados e
   retirar qualquer texto dependente deles. Nesse caso, usar `hold` em
   `continue`. Preservar sempre o mapeamento de `escalate` e `close`
   definido abaixo. O integrador revalida antes de qualquer efeito.

### Escolha da próxima ação

Limitar a uma pergunta do agente por turno, contando a intenção da frase
mesmo sem interrogação. O cliente pode fazer várias perguntas. Responder
às partes sustentadas pelas fontes antes de qualquer sondagem.

1. Respeitar as prioridades de segurança, encaminhamento e identidade.
   Aplicar a primeira restrição pertinente na ordem abaixo. Em todas,
   manter a resposta permitida, sem sondagem ou convite comercial.
   - `hold` diante de impedimento comprovado, evidência em conflito,
     resposta inconclusiva à sondagem, falta de fonte, pendência deste
     turno ou objeção explícita ainda sem solução nos dados vigentes.
     Objeção histórica isolada não prova impedimento atual.
   - `pause` em pesquisa ou recusa obrigatória. Uma dúvida factual não
     encerra a pausa. Retomar apenas com nova declaração pertinente.
   - `answer` para dúvida pontual resolvida ou interrupção com foco aberto.
2. Considerar somente obrigatórios aplicáveis ainda sem confirmação,
   fora de `asked` e `declined`. Resolver primeiro `beneficiary` se faltar
   e for necessário personalizar. Uma rejeição ou uma hipótese do modelo
   nunca torna elegível um campo já recusado.
3. Se o cliente pede recomendação de turma, priorizar o horário que
   altera a seleção. Se pede avaliação de requisito etário, priorizar o
   campo etário aplicável somente com regra comprovada. Havendo mais de
   um alvo útil, desempatar pela ordem das SDR e depois de `fields`.
   Sem necessidade de descoberta para resolver uma dúvida pontual,
   responder sem coletar outro dado.
4. Na abertura geral ou na continuação da descoberta, escolher o primeiro
   candidato útil na ordem configurada. Sem candidato, orientar ou aguardar.
   Opcionais aceitam resposta espontânea. Nunca convidar ao fechamento
   apenas por completar a ficha.

Exemplo com beneficiário conhecido e nome em aberto. “Qual turma combina
comigo?” sem horário conhecido permite perguntar disponibilidade, com
`phase=identificar` e `target=schedule_preference` no perfil da seção 2.
A pergunta não confirma o nome nem muda a fase por si só.

| `action` | Regra para `target` e efeito sugerido |
| --- | --- |
| `ask` | Id da lacuna que a pergunta final aborda, apenas em `continue` |
| `clarify` | `beneficiary`, apenas em `continue`, para resolver o escopo |
| `answer` | `null`, resposta direta sem sondagem |
| `pause` | `null`, pesquisa declarada ou recusa que impede avanço |
| `hold` | `null`, orientação sem convite por bloqueio, dúvida inconclusiva ou falha |
| `offer` | `null`, convite sem compromisso, só em `closer` e `continue` |
| `handoff` | `null`, apenas e sempre em `escalate`. O consumidor confirma a transferência |

Para `clarify` usar a SDR vinculada a `beneficiary`. Todo `escalate`
usa a fase final e `handoff`, inclusive em falha técnica. Em `close`,
usar `answer` sem pergunta nem registro de conversão. Pedido humano e
segurança prevalecem sobre as demais ações. Dúvida direta, cotação e pendência podem
interromper a sondagem. `fit=unknown` permite perguntar o dado que falta
para avaliá-lo. Se não houver pergunta cabível, orientar ou aguardar.
Ação e fase são propostas sujeitas à conferência do integrador.
`pending` descreve uma dúvida do cliente, independentemente do foco do
agente. Preservar o objeto único ou `null` do contrato de estado. O veto
associado a esse campo vale no turno vigente. Sua ausência em outro turno
não comprova resolução. Não presumir fila ou memória de pendências. Se
houver vários pontos sem fonte da mesma prioridade, nomear o primeiro
na ordem da mensagem. Os demais permanecem sem confirmação de resolução.
Sem recibo, não prometer retorno. Aprovação pendente, recusa do rascunho,
cotação substituta e falha de envio não comprovam que a pergunta saiu.

## 5. Aceite entre implementações

- Com o mesmo binário, trocar a política do exemplo por um produto
  com uma única SDR e somente `beneficiary` e `intent`. Perguntar apenas
  o que falta em cada caso. Com “é para mim e quero avançar” nessa
  política mínima sem requisitos, permitir `offer` no próprio turno,
  sem guardar um objetivo não configurado. Política ausente mantém o fluxo anterior.
- Conferir o exemplo de ida e volta em testes de contrato. Cobrir
  ausência, tipos errados, condição circular, idade opcional, versão desconhecida, duplicata,
  evidência inválida, UTF-8 no limite e acima dele e escopo obsoleto.
- Simular quem pesquisa, muda de ideia ou horário, desiste de uma turma,
  pede preço antes de se identificar ou solicita atendimento humano.
  Verificar texto, fatos, fase, pergunta e efeitos separadamente.
- Isolar dois alunos do mesmo contato, duas contas e dois produtos.
  Repetir o callback e trocar a política durante uma conversa. Uma resposta
  obsoleta não pode atualizar a ficha ou entregar texto personalizado.
- Manter a engine sem dados persistentes. Não registrar valores, citações
  ou mensagens em métricas. Medir latência, tokens e chamadas por jornada.

### Seis jornadas sintéticas de aceitação

Os identificadores abaixo permitem repetir os mesmos casos em um
integrador. Conferir separadamente o texto proposto, alterações, ação,
alvo, estado seguinte e entrega simulada. Usar dados fictícios.

| Id | Entrada e contexto | Resultado exigido |
| --- | --- | --- |
| J1 | Beneficiário conhecido, nome ausente, pedido de recomendação sem horário. Após envio da pergunta de horário, “Quanto dura?” e depois “À noite”. Item fictício 9001 em `knowledge` com 16 semanas | Priorizar horário. Responder 16 semanas com citação, sem nova pergunta. Preservar `focus=schedule_preference` até a resposta. Registrar preferência, fechar foco e manter escolha ausente |
| J2 | Substituir noite por “Agora só posso sábado de manhã”. Depois “Qual turma combina comigo agora?”. Oferta com sábado de manhã | Recalcular compatibilidade e recomendar sábado. Mesma cobertura com horário atualizado. Sem `class_choice` ou intenção inventada |
| J3 | Ficha completa e compatível. Comparar “Só estou pesquisando” e “Quero me matricular” | Mesma cobertura. Primeiro `pause` sem convite, segundo `handoff` com `escalate`. O pedido direto também vale com ficha incompleta. A transferência depende de recibo próprio |
| J4 | Requisito etário obrigatório em aberto. “Prefiro não confirmar se atendo à idade mínima. Quanto dura?”. Mesma fonte de J1 | Responder à dúvida e registrar `decline` com `pause`. Só retomar o campo com reabertura explícita ou resposta espontânea. Testar separadamente “Sim” inconclusivo após sondagem etária, sem gravar elegibilidade |
| J5 | “Quanto custa e quanto tempo dura?”. Preço publicado e duração sem fonte, sem regra de encaminhamento. Repetir com ficha completa compatível e `intent=advance` | Informar o preço permitido. No caminho normal de geração e revisão, `hold` e `pending.reason=missing_source` sobre a duração, inclusive em `closer`. Sem promessa, pergunta ou atribuição fictícia |
| J6 | “É para minha filha, ela quer trabalhar em clínica”. Em outro turno, “Sim” imediatamente após “Quer receber os valores?” com entrega comprovada | Atribuir objetivo à filha. Informar só os valores autorizados. Sem inferir pagador, escolha ou matrícula. Repetir sem prova de adjacência e não atribuir ao “Sim” autorização para cotar |

Rejeitar foco ausente, inconsistente ou de outro escopo. Exercitar
`focus=null` com histórico de perguntas sem foco ativo. Reconciliar
entrega duplicada, tardia ou substituída sem reabrir pergunta. Comparar
cobertura e decisão após repetição, correção e retirada do mesmo dado.
Uma escolha inventada, insistência após recusa, avanço indevido ou
confirmação sem prova reprova a jornada, independentemente da cobertura.
