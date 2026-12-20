# Histórico de alterações

## Em revisão

- Qualificação v1, quarta medição real: (1) todo passo com frase própria do motor (`ask`, `offer`, `pause`, convite de preço e o `hold` que não bloqueia nada, como o de uma ficha em que o nome foi perguntado e nunca respondido) agora converge para essa frase quando nenhum rascunho é publicável, seja por veto, rascunho vazio, revisão indisponível ou geração quebrada (erro do provedor, JSON inválido ou sem texto), desde que a fala só declare algo (`discovery`, sem "?") e não haja pendência real nem conflito. O texto vetado nunca sai. A geração quebrada deixa de virar encaminhamento só nesses passos; uma fala com pergunta sem resposta, um `hold` que bloqueia algo e o `escalate` deliberado em JSON válido seguem como antes (aviso honesto ou encaminhamento). O `hold` natural usa o mesmo texto do `pause`. O teste do `pause` que exigia `hold` para rascunho vetado passou a exigir o texto fixo; os que cobrem pergunta, `factual` e pendência com pergunta continuam. (2) Recusa explícita do item perguntado, nas palavras do cliente ("Prefiro não confirmar se ela atende à idade mínima."), é reconhecida por regra fixa quando o extrator a omite: a frase precisa de "prefiro não" ou "não quero/vou" mais um verbo de informar e o nome do item perguntado (idade, nome, objetivo, experiência, horário), sem "?"; a citação é a própria frase e a conferência ainda precisa concordar (se não concordar, a recusa sai sem segurar o turno). A rejeição pela conferência da reproposta do beneficiário já conhecido, com o mesmo valor, deixa de recusar a fala inteira (só essa reproposta sai); beneficiário diferente do conhecido continua recusando tudo.
- Qualificação v1, terceira medição real: (1) um "Sim" isolado logo depois do convite comprovado para informar os valores ("Se quiser, posso informar os valores do curso.", "Quer receber os valores?"; regra fixa e conservadora, última frase do último item do bot, sem outra pergunta antes) deixa de dar `hold` quando o extrator diz `inconclusive`: sem foco aberto e sem outro impedimento (conflito, objeção, correção recusada, troca de aluno, `blocked`), o plano é `answer`, o gerador recebe a instrução de informar os valores publicados e, sem rascunho aprovado, sai um texto fixo com o preço à vista de `grounded_facts` (mesmo gate financeiro). Sem preço à vista publicado, sem comprovante (último item não é do bot), convite escrito pelo cliente, outro assunto, `_CLARIFY_TEXT`, `_PAUSE_TEXT`, "acho que sim" e "não" seguem em `hold`. Nunca grava `intent`, `payer` nem `class_choice`. (2) Plano `offer` ou `ask` em fala `discovery` sem "?", sem pendência nem conflito, cujos rascunhos o revisor vetou: o texto vetado nunca sai, e sai só a frase do próprio motor ("Gostaria de conversar sobre o próximo passo?" ou a pergunta do catálogo), mantendo a ação, em vez de "Não tenho informação segura". Fala com pergunta continua em `hold`. O teste que exigia `hold` para o veto de um rascunho após uma declaração protegia que nada do rascunho vetado sai e que dúvida do cliente não vira pergunta do catálogo; ele passou a usar uma fala com pergunta, e a declaração sem pergunta ganhou teste próprio.
- Qualificação v1, validação item a item: cada `change`, `fact` e `clear` da extração é validado sozinho, e o item inválido sai enquanto os demais continuam (antes, um item inválido derrubava a fala inteira: campo de estado repetido em `changes`, `student_name` atribuído à pessoa errada, `clear` fora do formato...). Na extração: `set` de campo de estado em `changes` com o mesmo valor do fato conta uma vez, sem fato vira fato com a mesma citação, e o mesmo id com valores diferentes sai por inteiro; `age_eligible` derivado de um `student_age` que saiu também sai. Em `supported_changes` e nas travas de estado: exatamente as mesmas verificações, mas item a item (`beneficiary` inválido continua recusando tudo). Um item recusado (na limpeza, na conferência ou nas travas) mantém os outros itens, mas o turno fica em `hold` quando é `decline`, `reopen` ou `clear`, um impedimento (`constraint`, `objection`), um item de idade que a política coleta, ou uma correção de campo que já tem valor vigente diferente (`known` ou fatos); item recusado em campo vazio não bloqueia. `student_age` que sai só por não ser coletado não afeta `age_eligible`; `student_age` inválido ou reprovado derruba apenas `age_eligible=True` (o `False` é impedimento e segue as próprias verificações). `clear` redundante com valor novo sai sem `hold`. Itens com `id`/`op` fora de formato (lista, objeto) saem sem abortar o turno. Prompt de extração: a idade declarada é comparada com o mínimo explícito das fontes e registrada como `age_eligible` quando a política coleta `age_eligible` e não `student_age` (os dois configurados: os dois); sem mínimo explícito ou com fontes contraditórias, `age_rule=false` e nada de idade; pergunta ou hipótese não registra idade; "Não deduza idade mínima" passou a proibir só inventar o mínimo. A conferência aceita a conversão correta e reprova a que contradiz o mínimo publicado. Sem conversão em código. Continuam recusando a fala inteira: JSON ilegível, chaves ausentes, `kind` inválido, limites do contrato, `beneficiary` inválido ou duplicado, e conferência ausente ou malformada. Conflito com o cadastro verificado mantém o comportamento. Regressão: `tests/fixtures/extractor-forms.json` guarda 21 formas reais de resposta do extrator (sintéticas) com o resultado esperado.
- Qualificação v1, segunda medição real: (1) item de `clear` no formato exato `{"kind","quote"}` vira o `kind`; outro formato continua inválido. `clear` de um `kind` que também ganha valor novo nos fatos da mesma fala sai da lista, porque gravar o novo já substitui o antigo; se a conferência reprovar o fato novo, o valor antigo permanece. `clear` sem fato novo segue para a conferência como antes (inclusive a exigência de retratação de `class_choice`). Antes o objeto em `clear`, ou a interseção com os fatos, descartava a correção inteira. (2) Plano `pause` sem rascunho aproveitado, sem pendência, conflito nem texto vetado, em fala `discovery` sem "?": responde o texto fixo "Entendi. Se surgir alguma dúvida, é só perguntar." e mantém `pause`, em vez de "Não tenho informação segura". Um "Sim" logo depois desse texto dá `hold`, como depois do esclarecimento.
- Qualificação v1, ajustes da medição real: os prompts da extração e da conferência dizem que abertura geral e fala que só declara dado ou interesse (inclusive querer avançar), sem dúvida nem pedido, são `discovery` e não são pedido direto (antes "Gostei. Quero avançar." virava `factual` e `hold`). O prompt de geração v1 avisa que qualquer "?" descarta a fala. Com plano `ask` e nenhum rascunho aproveitado (perguntas próprias descartadas, texto vazio), a resposta é só a pergunta do catálogo, mantendo `ask` e o alvo, sem passar pelo revisor (texto fixo, não afirma nada da oferta). Não vale após pendência real, conflito de fonte, escalonamento, encerramento, bloqueio ou rascunho com texto vetado pelo revisor, que seguem em `hold`. Legado sem mudança.
- Qualificação v1: os prompts da extração e da conferência dizem que abertura geral ("quero saber do curso", "quero informações") não declara `intent`: `research` exige dizer que está só pesquisando ou comparando; `considering`, que está pensando ou avaliando; `advance`, que quer avançar.
- Qualificação v1, conferência da extração por item: em vez de um único `{"valid":bool}` para a fala toda, o revisor devolve `{"rejected":[ids ou kinds],"kind_ok":bool}` e só o item reprovado cai. Um item duvidoso (ex.: `payer`) ou um `kind` discutível já não descarta dados, correção e intenção do mesmo turno. `beneficiary` reprovado recusa toda a proposta (os demais itens dependem dele); `kind_ok=false` mantém os itens aprovados e segura o turno em `hold`, sem coleta nem convite. Resposta ausente, malformada ou com id desconhecido (o rótulo `kind`, o nome do kind e `age_rule` são aceitos) recusa a fala inteira, como antes. A conferência usa o perfil do revisor (`LLM_REVIEW_MODEL`/`LLM_REVIEW_EFFORT`). Proposta sem `changes`, `facts`, `clear` nem `age_rule` não chama a conferência, qualquer que seja o `kind`. Um item de campo que a política não coleta (ex.: `payer`) cai sozinho em vez de recusar a proposta; campo inaplicável ao beneficiário continua recusando tudo. As travas de `supported_changes` e dos fatos verificados continuam depois desta etapa.
- Qualificação v1: abertura geral (`kind=discovery`, sem "?" na fala) ignora o `pending_topic` do gerador, que não é dúvida do cliente (tópico inventado ou a própria saudação), e o passo planejado (ex.: pedir o nome) não vira `hold` com "Não tenho informação segura". Dúvida pontual (`factual`) ou fala com "?" continua virando pendência. Caminho legado sem mudança.
- Qualificação v1: depois do esclarecimento "Só para esclarecer: o curso é para você ou para outra pessoa?" (que não deixa foco nem `asked`), um "Sim", "Pode ser" ou "Não" deixa de ser lido como aceite de convite e vira `hold`, sem mudança e com o beneficiário ainda vazio. Respostas reais ("É para mim", "Para minha filha") continuam aceitas; "Sim" após convite entregue continua `answer`. Texto do esclarecimento é uma constante usada na saída e na condição. Contrato, prompt, modelo e caminho legado não mudam.
- CI passa a medir cobertura de linhas e ramos dos testes sem LLM real, com relatório XML e integração SonarQube Cloud opcional; sem novo gate obrigatório.

- Telemetria: a linha `llm_call` ganha `cache_write_tokens`, lido de `usage.prompt_tokens_details.cache_write_tokens` quando o modelo/provedor informa (alguns informam, outros não). Ausente ou inválido fica `None`, nunca zero. Só contagem, sem conteúdo.
- Teste: jornada sintética de dez turnos (sete sem a fonte de duração, três com a fonte 9001) em `tests/fixtures/journey-ten-turns.json` e `tests/service/test_ten_turn_journey.py`, sem LLM real. Texto, estado, citação e pendência são verificados por funções separadas, cada uma com teste de que reprova sozinha.
- Conflito com o cadastro verificado (v1): uma mudança que contradiz ou apaga um dado `verified`
  (ex.: outro nome de tratamento) deixa de derrubar a proposta inteira. Só essa mudança cai; as
  demais mudanças e os fatos independentes do mesmo turno (ex.: objetivo) são mantidos, a ação é
  `hold` (sem convite nem nova sondagem, mesmo com a ficha completa) e a resposta ganha um aviso
  declarativo de catálogo ("O nome que você informou é diferente do que consta no cadastro, e por
  aqui não consigo alterá-lo."), sem pergunta, sem prometer alteração e sem repetir os valores.
  O aviso acompanha a resposta às dúvidas do turno, não a substitui. Evidência inválida em
  qualquer outra mudança continua rejeitando a proposta inteira.
- A guarda de frase de checagem ("Preciso confirmar se a turma de quarta à noite...") só deixa
  passar a turma cujo dia, período, relógio e código (quando citado) vêm da mesma opção de uma
  fonte da oferta (playbook, `knowledge`, rótulos dos fatos canônicos). Antes juntava as
  palavras de todas as fontes: "quarta de manhã" + "sábado à noite" autorizava "quarta à noite",
  a fala do cliente ("só posso quarta à noite") valia como oferta e "19:00" autorizava "21h".
  O pareamento estrito só vale para a forma inequívoca de uma frase (`(dia+ horário)+`, como
  "quarta de manhã e sábado à noite" ou "quartas e sextas à noite"). Outra forma com dia e
  horário ("à noite, às quartas, das 19h") vira uma opção frouxa com todos os tokens da frase, e
  dia e horário em frases separadas da mesma fonte ("Dia: quarta. Horário: 19h.") também: tudo o
  que está lá chega ao revisor, inclusive uma combinação inexistente. Nunca se cruzam fontes
  nem itens. O cliente pode repetir o pedido ("a turma que você pediu") e a pergunta de
  existência ("se há turma à noite") continua indo ao revisor. Dia abreviado ("seg e qua") ou
  numerado ("2ª e 4ª feira") conta como o nome do dia só em contexto de dia (lista, faixa,
  "feira" ou horário ao lado); uma faixa de horário cobre os períodos do início até antes do
  fim ("das 8h às 17h" é manhã e tarde), e o relógio é só o início. Limite: só dia, período,
  relógio e código, em frase de checagem declarativa; afirmação direta e atributos do curso
  seguem com o revisor.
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
