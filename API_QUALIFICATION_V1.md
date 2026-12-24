# Extensão de API • Qualificação por produto v1

18/12/2026 · [Issue #41](https://github.com/alessandropcostabr/commercial-reasoner/issues/41) · Implementada na engine

O [contrato HTTP vigente](./API_CONTRACT_LATE.md) continua valendo. A engine
aceita a chave `qualification` desde a PR #43 (`cfd59d0`); `c731fb7` e versões
anteriores a recusam. Os exemplos abaixo são fragmentos com dados fictícios. O
integrador só habilita o envio depois de testar o seu lado. A seção 6.9 ainda é
proposta, sem implementação.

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

Formular a sondagem para obter uma declaração, de preferência como escolha
entre opções (“Você já trabalha na área ou vai começar do zero?”), nunca como
pergunta de sim ou não. O horário vira escolha quando o `playbook` traz uma única
linha `Opções publicadas de horário: <dia> de <período>; <dia> de <período>.`
com duas ou três opções. Sem ela, a pergunta é aberta. Um “sim” ou “não” isolado é insuficiente para preencher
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

O rascunho do gerador ouve, responde e dá valor com fato que tem fonte, em até três frases
declarativas, com uma instrução por `action`. A única pergunta e o único convite continuam
sendo os do catálogo: frase do rascunho com "?" sai sozinha, e o resto segue para a revisão.
Se não sobrar nada, vale a regra do rascunho vazio.

Itens da base que divergem numa fala que só declarou algo não geram pendência nem `hold`: a
fala é refeita e, se divergir de novo, sai só a frase do passo planejado.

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
rotulado `factual`. Nenhum veredito da conferência é alterado. O mesmo vale para
a fala que é só a resposta à pergunta em foco, com os mesmos limites.

Em `ask`, o revisor julga todo o texto escrito pelo gerador. A pergunta do catálogo,
que é fixa e não afirma nada sobre a oferta, entra depois da revisão.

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
   - `answer` para interrupção com foco aberto, ou dúvida pontual resolvida
     sem pergunta cabível pelo item 3.
2. Considerar somente obrigatórios aplicáveis ainda sem confirmação,
   fora de `asked` e `declined`. Resolver primeiro `beneficiary` se faltar
   e for necessário personalizar. Uma rejeição ou uma hipótese do modelo
   nunca torna elegível um campo já recusado.
3. Se o cliente pede recomendação de turma, priorizar o horário que
   altera a seleção. Se pede avaliação de requisito etário, priorizar o
   campo etário aplicável somente com regra comprovada. Havendo mais de
   um alvo útil, desempatar pela ordem das SDR e depois de `fields`.
   Dúvida pontual respondida com fonte, sem foco aberto, fecha com a próxima
   pergunta do catálogo (`ask`), se houver candidato pelo item 2. Sem saber para
   quem é o curso, a única pergunta possível nesse caso é `beneficiary`. Se a
   resposta não puder ser dada, a pergunta não sai no lugar dela.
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

## 6. Errata #61 • Ato conversacional e próxima ação

22/12/2026 · [Issue #61](https://github.com/alessandropcostabr/commercial-reasoner/issues/61) ·
**Regras decididas pelo mantenedor (D1–D10 e decisão 7), implementadas na PR
de código da #61 (6.10).** Onde esta seção contradiz as seções 1 a 5, vale
esta seção.

### 6.1 Comportamento em `cdf57a5`, antes da correção (medido sem LLM real)

Reprodução determinística em `tests/service/test_issue_61_conversational_acts.py`.
Extrator, gerador e revisor são dublês, e o restante do código roda de verdade.
Dois testes passam só pelo provedor falso, com extração, conferência e geração
reais. Na PR de código esses testes passaram a conferir as regras abaixo, sem
nenhum `xfail` restante.

| Ramo | Caminho provado em `cdf57a5` | Hipótese, não provada |
| --- | --- | --- |
| (i) "Isso" após o resumo da pausa | "isso" não está em `AFFIRMATIVE`, então a regra de adjacência (`reasoning.py:759`) não roda e o rótulo do extrator decide. Com `inconclusive`, `blocked`, extração falha (plano `hold`) ou `factual` (plano `pause`), sem rascunho publicável (dois vetos, rascunho vazio ou com "?"), a saída é `reasoning.py:907`: `hold` + "Não tenho informação segura…". Com `discovery` esse texto é impossível: sai `pause` com a frase de cortesia. Depois da cortesia fixa, um "Sim" é sempre `hold` (`reasoning.py:769-770`). | Qual rótulo o extrator deu no turno 4 e por que os dois rascunhos não saíram. O caminho v1 não registra o rótulo nem o motivo do fallback (D10). |
| (ii) "Sim" ao convite vago | `_OFFER_INVITE` não nomeia ação. O "Sim" adjacente vira `kind=factual` (`reasoning.py:771`) e não é convite de preço. Com `inconclusive`, o plano é `hold`. Com `discovery`/`factual`, é `answer`. Com rascunho aprovado, sai texto livre do gerador, sem passo definido. Sem rascunho, `hold` + "Não tenho informação segura…". Nada é gravado. Repetir "Quero avançar." repete o convite. | O que o gerador escreveria no `answer`. |
| (iii) Avançar com obrigatório já perguntado | Nome em `asked`, sem foco: `eligible=()` (`product_qualification.py:351`), a fase não chega a `closer` (`:349`) e `discovery` sem candidato é `hold` (`:383-384`), com a cortesia de pausa ou "Não tenho informação segura…" conforme o rótulo. Nome em `declined`: `pause` mesmo com `intent=advance` (`:373`). Foco aberto no nome: `answer`, e sem rascunho "Não tenho informação segura…". A intenção é gravada nos três casos. | Frequência real de cada rótulo. |
| Confirmação breve como evidência | `supported_changes` só recusa a citação breve quando `bare_reply` está em `AFFIRMATIVE`/`HEDGED` (`product_qualification.py:521`). Com a conferência aprovando, `intent=advance` citando "Isso", "Isso mesmo", "Exatamente" ou "Obrigado" entra em `changes`. Logo depois da pergunta de intenção do catálogo, com a ficha completa, o mesmo turno vira `offer`. "Sim" e "Certo" são recusados. A barreira literal do LATE aceita "Isso" (achado do LATE), então só o CR pode deixar de emitir essa evidência. | Frequência com que o extrator real propõe e a conferência real aprova esse item. |

Os quatro casos têm a mesma raiz. O motor não distingue o **ato** da fala (o
que ela faz em relação à última mensagem entregue). O texto de falta de fonte
é a saída genérica de qualquer turno sem rascunho publicável, inclusive
quando o cliente não perguntou nada. E o `offer` não tinha ação concreta
para nomear.

### 6.2 Camadas de interpretação

Sem novo enum de wire. As camadas são internas ao motor e só a decisão final
usa o contrato vigente (`action`, `outcome`, `changes`, `state_update`,
`pending`).

| Camada | O que é | Onde vive | Pode autorizar |
| --- | --- | --- | --- |
| Ato conversacional | O que a fala faz em relação ao último item **entregue** (`history[-1]`, `role=bot`, mesma conversa): reconhecer, aceitar, negar, corrigir, perguntar, declarar | Rótulo interno do extrator (`TurnProposal.kind`, que não é wire) combinado com a adjacência verificada em código | Só o que o item adjacente ofereceu de forma reconhecida |
| Informação explícita | Valor declarado com citação literal da mensagem atual | `changes`, `state_update.set` | Preencher campo, nunca ação |
| Hipótese contextual | Leitura plausível que orienta tom e próxima pergunta (ex.: "penso em fazer faculdade" → possível exploração antes da graduação) | Só no texto, nunca em `changes`/`facts` | Nada |
| Confiança e escopo | Beneficiário, produto, revisão, `scope`, conflito com `verified` | `Identity`, `clarify`, conflitos | Bloqueia |
| Intenção | `intent` = `research`, `considering` ou `advance` | `known` | Libera convidar, nunca executar |
| Ação autorizada | O passo que o motor pode propor ou que o integrador executa | `action` + `outcome` | Só o integrador executa e confirma |

A hipótese contextual segue a seção 3: não confirma dado, não vira fato nem
consentimento. Quando tiver efeito em elegibilidade, preço, terceiro ou
consentimento, pede confirmação específica.

**Reconhecimento do ato (D9).** O ACK é reconhecido pelo sentido: um rótulo
interno do extrator, `acknowledgement` (confirmação ou agradecimento que não
declara dado nem pede nada), combinado com a adjacência verificada em código.
`AFFIRMATIVE` e `HEDGED` não crescem e não se cria lista de palavras. Os dois
continuam só com o papel atual (sim/não adjacente e hesitação). O rótulo sem
adjacência é ambiguidade. A adjacência sem o rótulo segue o fluxo normal, com
o invariante I2.

O aceite e a recusa do convite de passagem seguem a mesma regra: rótulos
internos `acceptance` e `refusal` do extrator (fala que aceita ou recusa, com
quaisquer palavras, a passagem proposta na última mensagem), combinados com a
adjacência ao convite entregue (6.4). Fora dessa adjacência, os dois são
ambiguidade. O rótulo nunca supera o que o código recusa: hesitação, "?",
"não" na fala, confirmação breve (só "sim" aceita, D2), bloqueio do turno ou
`fit=fail`.

**Exceção ao D9 (decisão do mantenedor de 22/12):** lista fechada permitida só
do lado de recusar evidência. Uma classe gramatical fechada de confirmações
breves (anafóricos e interjeições de concordância ou agradecimento) recusa a
fala e a citação como evidência de campo (I13). Ela nunca reconhece o ACK.

### 6.3 Matriz de atos × ações

"Adjacente" quer dizer que o último item de `history` é do bot e é o texto
entregue, como na seção 3.

| Ato | Condição | Escrita | `action` / `outcome` | Texto |
| --- | --- | --- | --- | --- |
| ACK de resumo ou pausa (D6) | Rótulo `acknowledgement` adjacente a item do bot sem pergunta (resumo, cortesia de pausa, ACK anterior), sem foco aberto | Nenhuma: `changes=[]`, `state_update` vazio | `pause` se `intent=research`, senão `answer`; `continue` | ACK curto, sem pergunta, convite, preço ou promessa. Referência (não fixada em código): "Perfeito! Se surgir alguma dúvida sobre o curso, estou à disposição." |
| Aceite de informação | Breve afirmativo adjacente a convite informativo reconhecido (hoje só o de preço, seção 3) | Nenhuma | `answer`; `continue` | Só a informação oferecida, com fonte (regra vigente) |
| Aceite da passagem (D2, D9) | Afirmativa curta clara ("sim", "s", "ok", "okay", "claro", "certo", "beleza", "uhum", "aham", "pode", "pode sim") adjacente ao primeiro convite de passagem entregue (6.4), declaração explícita de avanço adjacente a ele, ou aceite com outras palavras (rótulo `acceptance`) adjacente a ele, sem "?", sem "não", sem hesitação e sem ser confirmação breve. "Pode ser", "talvez", "acho que…" e todo o `HEDGED` nunca aceitam | Nenhuma | `handoff`; `escalate` | Texto neutro de `escalate`. O LATE executa e confirma com o próprio recibo (`transfer_id`) |
| Negativa breve (D8) | "Não" breve adjacente a resumo | Nenhuma | `hold`; `continue` | Referência: "Tudo bem. Se algo do que eu disse não estiver certo, é só me contar." |
| Correção com conteúdo | Fala que corrige um dado ("Não, é para minha filha") | Fluxo normal, com evidência e `clarify` | Regra vigente | Regra vigente |
| Recusa da passagem (D8) | "Não" breve ou recusa com outras palavras (rótulo `refusal`) adjacente ao convite de passagem | Nenhuma (`intent` não muda) | `pause` se `research`, senão `answer`; `continue` | Referência: "Tudo bem, sem problema. Se quiser falar com a secretaria depois, é só me avisar." Sem novo convite |
| Ambiguidade | Rótulo `acknowledgement`, `acceptance` ou `refusal` sem adjacência, hesitação (inclusive ao convite de passagem), "sim" ou "não" breve a item que não é convite reconhecido (pergunta, convite vago antigo ainda no histórico), qualquer que seja o rótulo | Nenhuma | `hold`; `continue` | Regra vigente da sondagem em foco. Sem foco e sem "?", a cortesia fixa de pausa, sem rascunho, sem oferta e sem convite (`fallback=ambiguous_reply`); nunca o texto de falta de fonte (I2) |
| Pergunta real sem fonte | Fala com pergunta ou pedido sem fonte, inclusive "Isso. E quanto dura?" | Declarações do turno, como hoje | `hold`; `continue`; `pending.reason=missing_source` | Aviso honesto vigente, sem promessa de retorno |
| Pedido humano ou matrícula direta | Regra vigente (seção 4, J3) | Como hoje | `handoff`; `escalate` | Como hoje |

As frases de referência do ACK, da negativa e da recusa orientam o gerador
(e, quando houver, a Academia, 6.9). Não são constantes do motor. Sem
rascunho publicável, sai a cortesia que o motor já tem para `pause` e para o
`hold` natural. O convite de passagem é diferente: é texto do catálogo do
motor, porque o "sim" seguinte só vale se a adjacência for verificável.

### 6.4 Convite só para a passagem à equipe (D1)

O convite vago "Gostaria de conversar sobre o próximo passo?" deixa de
existir. A única ação concreta que um convite pode nomear é a passagem para a
equipe ("falar com a secretaria"): `handoff` + `escalate`, executada pelo LATE
com recibo próprio (`transfer_id`). Texto proposto para o catálogo, a revisar
na PR: "Quer que eu passe seu atendimento para a secretaria?".

| Ação | Existe hoje? | Pré-requisitos para o motor propor |
| --- | --- | --- |
| Informar com fonte (`answer`) | Sim | Fonte em `grounded_facts`, `knowledge` ou `playbook`; revisão |
| Informar valores após convite reconhecido (`answer`) | Sim (seção 3) | Preço à vista publicado; adjacência; política de preço (#59) |
| Perguntar item da ficha (`ask`) | Sim | Seção 4 |
| Convidar à passagem (`offer`) e executá-la após o aceite (`handoff` + `escalate`) | Sim, hoje só por pedido explícito de humano ou matrícula | Requisitos de passagem atendidos (6.5), `intent=advance`, `fit≠fail`, sem `clarify`, conflito, objeção ou pendência no turno, sem convite de passagem já entregue no histórico visível (I7), salvo nova declaração de avanço no turno |
| Inscrição, matrícula, reserva, agendamento, envio de link ou material, pagamento | **Não.** O contrato não transporta ação verificada (API_CONTRACT_LATE.md, seção 6) | Não propor nem prometer |

O "sim" só aceita a passagem nomeada no item adjacente. Nunca inscreve,
reserva ou confirma matrícula, e a engine nunca afirma que a passagem
aconteceu.

### 6.5 Obrigatório para a ficha × obrigatório para a passagem (D3, D5)

- **Obrigatório para a ficha** é o `required=true` da política. Cobertura,
  fase e projeção da seção 1 não mudam, e a lacuna continua visível ao
  operador.
- **Obrigatório para a passagem** é o mínimo para entregar o cliente à equipe
  sem misturar escopo. É definido por produto. Nesta correção o padrão vale
  para todos os produtos: `beneficiary` definido e nenhum impedimento
  comprovado (`fit≠fail`). A forma configurável por produto, proposta como
  chave opcional `fields[].handoff_required` (booleano, padrão `false`,
  sempre `true` para `beneficiary`), é extensão do contrato. Depende do
  aceite do LATE (SDR-03) e não entra nesta correção.
- Ficha completa, `fit=pass` e `intent=advance`: `offer` com o convite de
  passagem (`closer`, regra vigente).
- **D3.** `intent=advance` com obrigatório da ficha faltando em `asked`
  (com ou sem foco aberto), com os requisitos de passagem atendidos:
  `handoff` + `escalate` no mesmo turno, com a ficha parcial. Sem convite
  intermediário e sem repetir a pergunta. `escalate` usa a fase final
  (seção 4), então nenhuma regra de fase muda.
- **D5.** O mesmo vale com o campo em `declined`. O campo recusado nunca é
  retomado nem citado como pendência ao cliente.
- **D4 (adiada).** A retomada única de campo fica fora desta correção. A
  regra vigente de não repetir pergunta continua.
- Obrigatório da ficha nunca perguntado (fora de `asked` e `declined`): a
  regra vigente continua (uma pergunta do catálogo). Fica a ponto de revisão:
  com `advance`, perguntar antes ou passar direto.
- Faltando requisito de passagem (beneficiário indefinido ou ambíguo):
  `ask`/`clarify` do beneficiário (regra vigente). Com `fit=fail`: `hold`
  sem convite (regra vigente). Elegibilidade nunca é inferida.

### 6.6 Invariantes

- **I1** Fala breve (ACK, sim, não, hesitação) nunca escreve campo, fato,
  `intent`, `payer`, `class_choice`, `decline` ou `clear`.
- **I2** "Não tenho informação segura para responder a esse ponto agora." só
  sai quando a mensagem atual traz pergunta ou pedido sem resposta segura.
  Turno sem pergunta nunca recebe esse texto, qualquer que seja o rótulo do
  extrator.
- **I3** O ACK não muda fase, não abre foco, não pergunta, não convida, não
  cita valor (#59) e não promete.
- **I4** "Sim" autoriza só o que o item adjacente ofereceu de forma reconhecida
  (informação ou passagem), nunca matrícula ou reserva.
- **I5** Nenhum convite a próximo passo que não seja o convite de passagem do
  catálogo.
- **I6** A engine nunca afirma execução. A passagem só existe com o recibo do
  LATE.
- **I7** Negativa nunca vira aceite. Convite entregue e não aceito não se
  repete sem nova declaração de avanço, qualquer que seja a resposta: recusa
  breve ou longa, hesitação, mudança de assunto. Recusa recebe a frase de
  recusa (D8); hesitação, a cortesia sem convite.
- **I8** Campo em `declined` ou `asked` não é perguntado de novo nesta correção
  (D4 adiada). A intenção de avançar leva à passagem com ficha parcial.
- **I9** Pergunta sem fonte mantém `hold` e `pending.reason=missing_source` e
  nunca é mascarada por ACK.
- **I10** Pedido humano, segurança, `clarify` de beneficiário, conflito com
  `verified` e gate financeiro continuam acima de todo ato.
- **I11** O ACK é reconhecido pelo sentido (rótulo do extrator) e pela
  adjacência, sem lista de palavras (D9).
- **I12** Ato breve reconhecido não acrescenta chamada de LLM. O custo fica
  igual ou abaixo do baseline.
- **I13 (decisão 7)** Confirmação breve solta ("isso", "sim", "exatamente",
  "obrigado", "certo" e equivalentes pelo sentido) nunca é evidência de campo
  da ficha, em especial `intent=advance`, nem na primeira extração nem na
  extração dirigida. O CR não emite essa citação em `changes` nem em
  `state_update`, mesmo que a conferência aprove. Mecanismo: o rótulo
  `acknowledgement` descarta os itens do turno, e os prompts de extração e de
  conferência proíbem o item. Em código, a classe fechada da exceção ao D9
  (6.2) recusa o item quando a **fala inteira** do cliente ou a citação é uma
  confirmação breve. Uma citação parcial de fala breve ("Si" de "Sim")
  também é recusada. O turno responde com a cortesia curta, sem pergunta e
  sem repetir a pergunta do campo. Nunca se pergunta de novo "quer seguir ou
  está pesquisando?".
- **I14 (D10)** Todo turno v1 registra uma linha `reason_decision` com
  `step=qualification` e `decision=label=<kind> plan=<action> fallback=<motivo|->`.
  Sem mensagem, citação, valor ou texto. O motivo é um identificador fechado
  (ex.: `no_publishable_draft`, `extraction_failed`, `blocked`, `pending`).

### 6.7 Casos de teste

Dados fictícios. "Resumo" é um texto do bot sem pergunta que recapitula a
ficha. Cada caso confere texto, `changes`, `state_update`, `action`,
`outcome` e `pending` separadamente, com rascunho aprovado e vetado. Para os
atos breves, o mesmo resultado vale para qualquer rótulo errado do extrator.
Nesse caso, sem `acknowledgement`, vale I2 em vez do ACK.

| Id | Contexto e fala | Resultado exigido |
| --- | --- | --- |
| C61-01 | Jornada de 22/12 sanitizada: política beneficiário/objetivo/intenção, ficha 3/3 com `research`, resumo gerado, "Isso" | `pause`, ACK curto, nenhuma escrita, sem "?" e sem o texto de falta de fonte |
| C61-02 | Mesmo contexto: "Sim", "Exatamente", "Obrigado", "Certo" | Igual a C61-01 |
| C61-03 | "Sim" depois da cortesia fixa de pausa | ACK, nenhuma escrita, sem o texto de falta de fonte |
| C61-04 | Resumo com `intent=considering`, "Isso" | `answer` + `continue`, nenhuma escrita, sem convite |
| C61-05 | "Isso" sem adjacência (history vazio ou último item do cliente) | `hold`, nenhuma escrita, frase neutra, sem o texto de falta de fonte |
| C61-06 | "Isso. E quanto dura?" sem fonte de duração | `hold`, `pending.reason=missing_source`, sem ACK |
| C61-07 | "Não" breve depois de resumo | `hold`, nenhuma escrita, frase da negativa (D8), nunca ACK afirmativo |
| C61-08 | "Não, é para minha filha" depois de resumo com beneficiário `self` | `clarify` (regra vigente) |
| C61-09 | Ficha completa, `fit=pass`, "Gostei. Quero avançar." | `offer` com o convite de passagem do catálogo, nunca o convite vago |
| C61-10 | "Sim" adjacente ao convite de passagem entregue | `handoff` + `escalate`, nenhuma escrita, sem afirmar matrícula |
| C61-11 | "Sim" ao convite de passagem com outra fala do cliente no meio | Não autoriza: sem `handoff`, nenhuma escrita |
| C61-12 | "Não" ao convite de passagem; no turno seguinte, "Ok" | Frase de recusa (D8), sem `handoff`, sem novo convite nos dois turnos, `intent` inalterado |
| C61-13 | "Talvez" ou "Acho que sim" ao convite de passagem | Sem `handoff`, nenhuma escrita |
| C61-14 | J6: "Sim" ao convite de valores | Inalterado: só os valores publicados |
| C61-15 | "Sim" ao convite vago antigo ainda no histórico, com qualquer rótulo (inclusive `factual` ou `discovery`) e rascunho aprovado ou vetado | Ambiguidade: `hold`, cortesia fixa, sem `handoff`, sem oferta, nenhuma escrita, sem o texto de falta de fonte |
| C61-16 | `advance` com nome em `asked`, sem foco | `handoff` + `escalate` com ficha parcial, sem repetir a pergunta |
| C61-17 | `advance` com nome em `declined` | `handoff` + `escalate`, sem `pause` e sem retomar o nome |
| C61-18 | `advance` com campo etário obrigatório (regra publicada) em `asked` | `handoff` + `escalate`. Elegibilidade nunca inferida, sem retomada |
| C61-19 | `advance` com `fit=fail` | `hold` sem convite (regra vigente) |
| C61-20 | `advance` com foco aberto no nome | `handoff` + `escalate`, sem repetir a pergunta |
| C61-21 | "Quero avançar." adjacente ao convite de passagem | Aceite explícito: igual a C61-10 |
| C61-22 | Pedido de atendente em qualquer ponto | `handoff` + `escalate` (regra vigente) |
| C61-23 | Todos os acima | Nenhum ACK, convite ou frase de recusa cita valor sem pergunta de preço (#59) |
| C61-24 | Foco em `intent` depois da pergunta de intenção do catálogo; "Isso", "Isso mesmo", "Exatamente" ou "Obrigado" com `intent=advance` proposto e aprovado pela conferência | Nenhum item em `changes`, sem `offer`; `hold` sem o texto de falta de fonte |
| C61-25 | Mesmo contexto: "Sim" ou "Certo" | Inalterado: item recusado (regressão da barreira vigente) |
| C61-26 | Foco aberto em qualquer campo e "Isso" como única fala | A extração dirigida não trata "Isso" como resposta: nada em `changes` ou `facts` |
| C61-27 | Qualquer turno v1, inclusive C61-01 | Uma linha `reason_decision step=qualification` com rótulo, plano e motivo, sem a fala do cliente |
| C61-28 | Fala breve com citação parcial ("Sim" citado como "Si", "Não" como "Nã", "Isso mesmo" como "Isso") | Nenhum item em `changes` ou `state_update` |
| C61-29 | Recusa longa ao convite de passagem (ex.: "Agora não, obrigado, só estava olhando."), rótulo `refusal` | Frase de recusa (D8), sem `offer`, sem `handoff`, sem novo convite, nenhuma escrita |
| C61-30 | Qualquer fala sem aceite depois do convite (recusa longa, hesitação, mudança de assunto), com qualquer rótulo | Nunca `offer`, `handoff` ou o texto do convite |
| C61-31 | Hesitação ao convite ("Hum, talvez.", "Acho que pode ser."), inclusive com rótulo `acceptance` | `hold` com a cortesia fixa, sem convite e sem `handoff` |
| C61-32 | Afirmativa curta clara do D2 ("Ok", "Beleza", "Pode", "S"...) logo depois do primeiro convite, com qualquer rótulo | `handoff` + `escalate`, nenhuma escrita. Com "?", depois de um convite anterior não aceito ou com `fit=fail`: sem `handoff`. "Pode ser", "Talvez", "Acho que pode ser" e confirmação breve fora da lista ("Ok, obrigado"): sem `handoff` e sem novo convite. Nenhuma dessas palavras entra como evidência (I13) |
| C61-33 | Aceite com outras palavras adjacente ao convite (ex.: "Pode passar para ela, por favor."), rótulo `acceptance` | `handoff` + `escalate`, nenhuma escrita |
| C61-34 | A mesma fala com outro rótulo, ou o rótulo `acceptance` sem adjacência ao convite | Sem `handoff`; sem adjacência, `hold` |
| C61-35 | Rótulo `acceptance` com "?", com "não" ou com hesitação na fala | Sem `handoff` |
| C61-36 | Rótulo `acceptance` com item proposto, ou com `fit=fail` | Sem `handoff`, nenhuma escrita |

Regressões que não podem mudar: J1–J6, Q1–Q9, o convite de preço (seção 3),
a extração dirigida fora de C61-26, `declares_only_advance` e o caminho
legado.

### 6.8 Decisões do mantenedor (22/12/2026)

| Id | Decisão | Onde |
| --- | --- | --- |
| D1 | A única ação concreta de convite é a passagem para a equipe ("falar com a secretaria"), `handoff`/`escalate` com recibo do LATE (`transfer_id`). Convite vago proibido | 6.4, I5 |
| D2 | Afirmativa curta clara ("sim", "s", "ok", "okay", "claro", "certo", "beleza", "uhum", "aham", "pode", "pode sim") adjacente ao convite de passagem entregue, sem "?", sem recusa anterior desse convite, sem bloqueio e sem `fit=fail`, resulta em `escalate` (redação de 22/12; antes, só "sim"). "Pode ser", "talvez", "acho que…" e todo o `HEDGED` nunca aceitam. Só aceita o convite: nunca é evidência de campo (I13). Nunca matrícula, reserva ou promessa | 6.3, I4, I6 |
| D3 | Avançar com obrigatório faltando leva à passagem com ficha parcial, sem repetir a pergunta. A SPEC separa obrigatório para a ficha de obrigatório para a passagem, por produto | 6.5 |
| D4 | Retomada única de campo adiada | 6.5, I8 |
| D5 | Campo recusado com avanço recebe o mesmo tratamento do D3, sem insistir | 6.5 |
| D6 | Confirmação breve depois de resumo ou pausa vira ACK curto, sem escrita, fase, ação ou pergunta. Frase de referência, não fixada em código. `pause` com `research`, senão `continue` sem efeito | 6.3, I3 |
| D7 | Silêncio (no-send) fora desta correção: `response_text` vazio dá 400 no LATE e não existe no-send | — |
| D8 | Frases da negativa breve e da recusa do convite propostas em 6.3, revisadas na PR | 6.3 |
| D9 | ACK pelo sentido: rótulo do extrator mais adjacência. Sem ampliar `AFFIRMATIVE` e sem lista de palavras. Vale também para o aceite e a recusa do convite de passagem (`acceptance`, `refusal`), com hesitação sempre bloqueando (follow-up de 22/12) | 6.2, I11 |
| D10 | Registrar, sem conteúdo, rótulo, plano e motivo do fallback ou hold no caminho v1 | I14 |
| 7 | Confirmação breve solta nunca é evidência de campo, em especial `intent=advance` | I13, C61-24 a C61-26, C61-28 |
| C61-24 | Opção (A): classe fechada só para recusar evidência, sem pergunta de confirmação (exceção ao D9) | 6.2, I13 |

Pontos para a revisão da PR: o texto do convite de passagem, as frases do D8,
a chave `handoff_required` (extensão futura) e o caso de obrigatório nunca
perguntado com `advance` (6.5).

### 6.9 Proposta, sem implementação: Academia SDR-02

Biblioteca versionada de experiência comercial para o **gerador**. Não é
fonte factual, não chega ao extrator, à conferência nem ao revisor como prova
e não substitui `grounded_facts`, `knowledge` ou `playbook`.

Unidade de ensino (JSON, um arquivo por situação, campos fechados):

| Campo | Conteúdo |
| --- | --- |
| `id`, `version` | `SDR-<nn>`, inteiro |
| `context` | Fase e ação do plano, campos conhecidos e lacunas, sem produto real |
| `last_delivered` | Tipo do item adjacente (resumo, convite informativo, convite concreto, pergunta do catálogo, cortesia, nenhum) |
| `utterance` | Fala e paráfrases, incluindo negativas e intenções múltiplas |
| `hypotheses` | Leituras aceitáveis, cada uma com risco (baixo: orienta o texto; alto: pede confirmação) |
| `evidence` | O que é declaração explícita e pode ser registrado |
| `must_not_confirm` | Campos e inferências proibidos (curso superior, matrícula, pagador, urgência…) |
| `moves` | Movimentos aceitáveis e proibidos (acolher, explorar, informar, convidar, pausar…) |
| `illustrative_reply` | Resposta ilustrativa com marcadores (`{curso}`), nunca valores ou fatos de oferta |
| `invariants` | Ids de 6.6 e do estado/ação esperado |
| `source_needed` | Tipo de fonte exigida se a resposta afirmar algo da oferta |

- **Onde ficaria:** dados em `src/commercial_reasoner/academy/` (pacote, sem
  dependência de produto, canal ou LATE) e testes em `tests/academy/`
  (esquema, ausência de dados reais, ids únicos, contraste positivo/negativo).
- **Frases de referência:** o ACK, a negativa e a recusa (6.3) entram como
  exemplos de unidades, não como constantes do motor.
- **Seleção sem inflar o prompt:** chave determinística (ato adjacente,
  `action`, `kind`, papel da fase, ids das lacunas) escolhe no máximo duas
  unidades por turno, com teto de tokens medido. Sem chamada extra de LLM e
  sem busca semântica nesta fase. Nenhuma unidade na conferência ou no revisor.
- **Conjunto inicial (12 a 20):** pré-faculdade; exploração profissional; mãe
  pergunta pela filha; idade e beneficiário ambíguos; trabalha de dia; "ficou
  pesado"; decisor ou pagador distinto; "quanto fica?"; "pode mandar"; "isso" e
  "sim" depois de ofertas diferentes; correção; "estou pesquisando" seguido de
  nova dúvida; conteúdo ou duração sem fonte. Cada um com par negativo.
- **Separação do QA:** o corpus de avaliação do QA continua inédito para o CR.
  O CR publica os ids e o hash das unidades para o QA conferir que não há
  sobreposição. Sem aprendizagem em produção e sem fine-tuning nesta fase.
- **Medida antes de crescer:** baseline sem academia no mesmo par
  modelo/revisão, depois com ela, com tokens por papel, custo, vetos e holds
  indevidos.

### 6.10 Estado da implementação

- Implementado: D1, D2, D3, D5, D6, D8, D9 (com a exceção de 6.2), D10, I2,
  I7 e I13. Testes em `tests/service/test_issue_61_conversational_acts.py`,
  sem `xfail`.
- Detalhes que o texto acima não fixava:
  - `acknowledgement` com item proposto ou com "?" na mensagem vira
    `inconclusive`, sem nenhum item (falha fechada).
  - `acknowledgement` adjacente ao convite de passagem não é aceite. É
    ambiguidade: só a afirmativa curta clara do D2, nova declaração de avanço
    ou o rótulo `acceptance` (com as recusas de 6.2) aceitam. Até o
    follow-up, o código aceitava qualquer `AFFIRMATIVE` afirmativo, inclusive
    "pode ser"; agora é a lista fechada `_SHORT_YES` do D2.
  - "Sem recusa anterior desse convite" em código: a afirmativa curta só
    aceita o primeiro convite entregue no histórico visível. Um convite
    anterior que não virou passagem não foi aceito (I7). Depois de nova
    declaração de avanço e novo convite, aceitam o rótulo `acceptance` ou o
    avanço declarado.
  - `acceptance` e `refusal` com item proposto ou com "?" viram
    `inconclusive`, como o `acknowledgement`. Nenhum dos três passa pela
    extração dirigida nem pela conferência.
  - A negativa usa a leitura vigente do "não" breve. A recusa do convite é o
    "não" breve ou o rótulo `refusal`, sem lista nova.
  - Hesitação em código: frase do `HEDGED` vigente, ou o radical "acho que"
    dele, em qualquer ponto da fala, palavra inteira. Só recusa o aceite e
    leva à cortesia; nunca reconhece nada.
  - I7 em código: com um convite de passagem entregue em qualquer ponto do
    histórico visível, `offer` vira o plano factual, salvo `intent=advance`
    declarado no próprio turno.
  - Logo depois do texto de `escalate` ("Entendi seu pedido."), um `escalate` do gerador (com ou sem tópico de `routing_rule`) vira `continue` sem rascunho nem tópico, e com "?" sai o aviso honesto (C61-37); em qualquer turno v1, `routing_rule` exige uma regra de encaminhamento no playbook, senão o tópico fica `missing_source` (C61-38); a regra de hesitação do prompt de extração vale só diante do convite.
  - A cortesia fixa da ambiguidade (`fallback=ambiguous_reply`) vale sem
    foco e sem "?". Depois do esclarecimento de beneficiário (seção 4), o
    "sim" breve continua `hold` pela regra vigente, com rascunho, para não
    perder a pergunta do esclarecimento.
  - Sem rascunho publicável e sem "?" na mensagem, o texto é a cortesia de
    pausa ("Entendi. Se surgir alguma dúvida, é só perguntar."). O aviso de
    pendência com tópico (`pending.reason=missing_source`) não muda.
  - D3 vale só com rótulo `discovery`, sem "?" e sem bloqueio no turno.
  - Motivos fechados do D10: `-`, `engine_sentence`, `no_publishable_draft`,
    `invalid_proposal`, `invalid_update`, `pending_notice`, `price_text`,
    `close_unreviewed`, `missing_duration`, `duration_review`,
    `brief_confirmation`, `ambiguous_reply`. O rótulo
    `none` indica proposta ausente: extração falha ou não executada.
  - I13 em código: `brief_reply` em `product_qualification.py` cobre o
    `AFFIRMATIVE`/`HEDGED` vigente mais `_BRIEF_CONFIRMATION`. Ela vale para a
    citação e a fala na barreira de `supported_changes`, nos fatos de estado e
    no disparo da extração dirigida (que não roda para fala breve). Com item
    recusado assim, o turno é `hold` com a cortesia e sem geração
    (`fallback=brief_confirmation`). Os aceites adjacentes (valores, passagem)
    continuam valendo.
  - Conteúdo de `_BRIEF_CONFIRMATION`: isso, isto, esse, essa, este, esta,
    aquilo, aí, mesmo, mesma, é, eh, pois, tá, bom, sim, s, ok, okay, certo,
    certa, certinho, exato, exata, exatamente, justamente, perfeito,
    perfeita, claro, beleza, combinado, correto, correta, verdade, positivo,
    ótimo, ótima, show, uhum, aham, obrigado, obrigada, brigado, brigada,
    obg, valeu, grato, grata, agradeço, muito, pode ("pode" entrou com a
    decisão do D2 de 22/12: aceita o convite, nunca é evidência). Só recusa quando **todas** as
    palavras da fala ou da citação são da classe ("Isso, quero avançar" vale
    pela citação "quero avançar").
