<p align="center">
  <img src="src/mcp_rag_api/static/brand/logo.svg" alt="Logo do Concilium" width="96" />
</p>

<h1 align="center">Concilium</h1>

<p align="center">
  <strong>A base de conhecimento open source e self-hosted para agentes de IA.</strong><br />
  Um espaço de notas para o time, como o Obsidian ou o Notion, que o Claude e os seus próprios agentes podem buscar, ler e escrever via MCP.
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>Português</strong> · <a href="README.es.md">Español</a>
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white" />
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" />
  <img alt="PostgreSQL + pgvector" src="https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white" />
  <img alt="Model Context Protocol" src="https://img.shields.io/badge/MCP-server-D97757" />
  <img alt="Licença: Apache 2.0" src="https://img.shields.io/badge/licen%C3%A7a-Apache%202.0-blue" />
  <img alt="Self-hosted" src="https://img.shields.io/badge/self--hosted-sim-2E8540" />
</p>

<p align="center">
  <img src="docs/assets/notes-dark.png" alt="Espaço de notas do Concilium: pastas, editor Markdown, wikilinks e backlinks" width="900" />
</p>

---

## Por que o Concilium?

Ferramentas como **Obsidian**, **Notion** e **Logseq** são ótimas para pessoas. Agentes de IA, porém, precisam de mais do que uma pasta de arquivos Markdown. Eles precisam de uma busca que entenda significado, de um jeito seguro de escrever de volta e de uma memória que passe de um chat para o outro.

**O Concilium é um backend de RAG de verdade, não um vault do Obsidian com arquivos `.md`.** O time escreve notas num espaço web limpo. Cada nota é quebrada em trechos, vetorizada e indexada ao salvar. Qualquer agente conectado via **Model Context Protocol (MCP)** ou pela API REST pode então consultar, inserir e atualizar esse conhecimento, com versionamento e detecção de duplicatas.

Os agentes também ganham uma casa: perfil (system prompt), memória persistente, resumos de sessão e tarefas, tudo guardado no banco. Um chat novo carrega esse contexto e **continua de onde o anterior parou**.

O que o Concilium entrega é **o contexto certo**, não uma conta menor. No nosso próprio teste (cinco perguntas reais sobre este projeto, Claude Code com e sem o Concilium), conectá-lo acrescentou cerca de 1.200 tokens por sessão e ~9% no custo. Em troca, o agente seguiu o procedimento de deploy atual; o agente sem ele leu um `AGENTS.md` desatualizado e errou. Quando a resposta está no código, ler o arquivo resolve igual; o Concilium se paga no que o código não diz: decisões, histórico, procedimentos, o trabalho em andamento.

## Recursos

**📝 Espaço de notas do time**
- Pastas dentro de pastas, sem limite de profundidade (como no Notion), editor visual com aba Markdown, tags e modelos de nota
- `[[Wikilinks]]` e backlinks, no estilo do Obsidian. Links para notas que ainda não existem se conectam sozinhos quando a nota é criada
- **Importação de vault Obsidian**: envie o `.zip` pela dashboard e acompanhe o progresso em tempo real — pastas viram coleções, notas viram documentos com vetorização completa, e re-importar atualiza em vez de duplicar
- Histórico de versões com restauração, detecção de conflito e rascunho local, para nada se perder

**🔎 RAG de verdade para agentes**
- Busca híbrida (**semântica + full-text**) em PostgreSQL + pgvector
- **Respostas que economizam tokens**: por padrão, um trecho curto por documento (~65% menos tokens por busca do que devolver os trechos inteiros), e documento grande é lido por seção (`outline`, `section`, `max_tokens`) em vez de inteiro
- Quebra automática em trechos, versionamento de documentos e **aviso de duplicata** antes de inserir
- Upsert por id externo, para sincronizar com CRM, site de documentação ou qualquer outro sistema

**🤖 Registro de agentes com memória**
- Perfis de agente com system prompt, escopos e as coleções que cada um pode acessar
- Memórias persistentes, resumos de sessão e tarefas: o `load_agent` restaura tudo num chat novo
- Governança com humano no circuito: o agente **propõe** mudanças no próprio perfil, pessoas aprovam, e a autonomia (opcional, por agente) só cobre ajustes simples de configuração de número ou sim/não (instruções e descrição sempre passam por uma pessoa)

**🕸️ Grafo de conhecimento**
- Grafo interativo com links explícitos e arestas de similaridade semântica
- Filtro por coleção, limite de similaridade ou nível de documento/trecho, e conexão de documentos com cliques

**🔐 Feito para times**
- **Gasto real das sessões** no Painel: o plugin do Claude Code envia o uso real de tokens de cada sessão (só contadores, nunca prompts ou código), por projeto e por cartão do quadro, com as sessões com e sem o Concilium lado a lado
- **Medidor de contexto**: por projeto e por agente, quanto texto os agentes receberam em comparação com os documentos inteiros por trás das respostas (estimativa, rotulada como tal; só contadores diários são guardados)
- Dashboard com métricas de uso, testador de busca RAG, chaves de API com escopos e papéis de usuário (leitor, editor, admin)
- Tema claro e escuro, com a interface em **inglês, português e espanhol**
- Log de auditoria de toda escrita, além de API REST com documentação OpenAPI interativa

**🔌 Embeddings plugáveis**
- Voyage AI, OpenAI, Hugging Face Inference (BAAI/bge-m3) ou um modelo 100% local, todos com 1024 dimensões
- Trocou de provedor? Um único comando `reindex` recalcula todos os vetores

## Telas

| Painel | Grafo de conhecimento |
|---|---|
| <img src="docs/assets/overview-light.png" alt="Painel do Concilium com gráficos de atividade e saúde da base" /> | <img src="docs/assets/graph-dark.png" alt="Grafo interativo do Concilium com links explícitos e similaridade semântica" /> |

## Concilium vs. Obsidian, Notion e bancos vetoriais puros

| | **Concilium** | Obsidian | Notion | Só banco vetorial |
|---|:---:|:---:|:---:|:---:|
| Notas do time com Markdown e `[[wikilinks]]` | ✅ | ✅ | ≈ (links e menções) | ❌ |
| Busca híbrida semântica + full-text nativa | ✅ | ❌ (plugins) | ≈ (Notion AI) | ≈ (só semântica) |
| Servidor MCP para o Claude e outros agentes | ✅ nativo | ≈ (plugins da comunidade) | ✅ (hospedado) | ❌ |
| Agentes **escrevem de volta** com versionamento e checagem de duplicata | ✅ | ❌ | ≈ | ❌ |
| Memória, sessões e tarefas de agentes | ✅ | ❌ | ❌ | ❌ |
| Aprovação humana para mudanças dos agentes | ✅ | ❌ | ❌ | ❌ |
| Self-hosted no seu próprio PostgreSQL | ✅ | ✅ (arquivos locais) | ❌ | ✅ |

<sub>A comparação considera os recursos nativos. Plugins e integrações podem acrescentar mais a cada ferramenta.</sub>

**Escolha o Concilium** se o seu time quer uma **alternativa open source ao Obsidian ou ao Notion** feita desde o primeiro dia para **agentes de IA e RAG**: um só lugar onde pessoas escrevem e agentes leem, buscam e aprendem.

## Início rápido

### Um comando (Docker)

Em qualquer servidor Linux com Docker:

```bash
curl -fsSL https://raw.githubusercontent.com/concilium-mcp/web-server/main/deploy/install.sh | sh
```

Ele baixa o compose para `~/concilium`, gera a senha do banco, sobe o app e um Postgres com pgvector e mostra um link do `/setup`. Abra no navegador: você cria a conta de admin, escolhe o provedor de embeddings (Hugging Face, seu próprio servidor, Voyage ou OpenAI; a chave é testada antes de salvar) e escolhe a IA para conectar: Claude, ChatGPT, Codex, Cursor, VS Code, Gemini CLI, Cline, Roo, Zed, LM Studio, Le Chat, n8n, Goose, opencode ou qualquer outra que fale MCP. Sem `.env` para editar e sem CLI. Rode o mesmo comando de novo para atualizar.

Dá para trocar o provedor depois em **menu do usuário → Configurações**, com barra de progresso da reindexação.

**Embeddings de graça na sua máquina.** Com 5 GB de RAM livres (8 GB no total com o Concilium e o banco), 2 núcleos e uns 6 GB de disco num processador x86_64, rode:

```bash
curl -fsSL https://raw.githubusercontent.com/concilium-mcp/web-server/main/deploy/install-embeddings.sh | sh
```

Ele confere RAM e disco, sobe o [text-embeddings-inference](https://github.com/huggingface/text-embeddings-inference) com o mesmo modelo bge-m3 do Hugging Face e mostra o endereço. Na mesma máquina do Concilium fica só na rede interna: escolha **Seu servidor** e use `http://embeddings`. Em outra máquina, ele gera uma chave e abre a porta 8080 (proteja com firewall ou VPN). Como o modelo é o mesmo, trocar entre Hugging Face e seu servidor não pede reindexação.

### A partir do código

**Requisitos:** Python 3.11+, [uv](https://docs.astral.sh/uv/) e PostgreSQL 16 com a extensão [pgvector](https://github.com/pgvector/pgvector).

```bash
# 1. PostgreSQL com pgvector (pule se você já tem um)
docker run -d --name concilium-db -p 5432:5432 \
  -e POSTGRES_USER=user -e POSTGRES_PASSWORD=change-me -e POSTGRES_DB=kb \
  pgvector/pgvector:pg16

# 2. Instalar
git clone https://github.com/concilium-mcp/web-server.git concilium
cd concilium
uv sync
cp .env.example .env   # defina DATABASE_URL, EMBEDDING_PROVIDER e a chave do provedor

# 3. Rodar (as tabelas são criadas no primeiro start)
uv run mcp-rag-api serve            # http://localhost:8000

# 4. Criar o primeiro usuário da dashboard e abrir http://localhost:8000/dashboard
uv run mcp-rag-api create-user --username voce --role admin

# 5. Criar uma chave de API admin para os seus agentes (exibida uma única vez)
uv run mcp-rag-api create-key --label eu --scopes admin
```

**Autenticação em dois fatores**: cada pessoa ativa em *menu do usuário → Segurança (2FA)*, com Google Authenticator, Authy, 1Password ou outro app TOTP, e guarda os códigos de recuperação. Perdeu o celular e os códigos? Um admin reseta em **Usuários**, ou pela CLI: `uv run mcp-rag-api reset-2fa --username voce`. Para guardar os segredos do 2FA cifrados no banco, defina `DASH_TOTP_ENCRYPTION_KEY` (opcional; veja o `.env.example`).

**Prefere Docker?** Uma imagem pública (linux/amd64 e arm64) é publicada a cada mudança na `main`: `ghcr.io/concilium-mcp/web-server`, tags `latest` e `sha-<commit>`. Passe as mesmas variáveis do `.env.example` com `-e` ou `--env-file`:

```bash
docker run -d --name concilium -p 8000:8000 \
  --add-host=host.docker.internal:host-gateway \
  -e DATABASE_URL=postgresql://user:change-me@host.docker.internal:5432/kb \
  -e EMBEDDING_PROVIDER=voyage -e VOYAGE_API_KEY=your-key \
  ghcr.io/concilium-mcp/web-server:latest
docker exec -it concilium mcp-rag-api create-user --username you --role admin
```

Coolify, Dokploy, Railway, Kubernetes e outros: veja o **[guia de deploy](docs/deploy.pt-BR.md)**. Para buildar você mesmo, o `Dockerfile.coolify` é a mesma imagem de produção. O `docker-compose.yml` é um exemplo que roda a API ao lado de um container Postgres já existente (rede externa `db_network`).

## Conectar seus agentes

**Claude (claude.ai, Desktop, celular)**: *Configurações → Conectores → Adicionar conector personalizado* com `https://seu-dominio/mcp`. O Claude abre a tela **Autorizar** do Concilium: entre com sua conta da dashboard, marque o que ele pode fazer (consultar, escrever, gerenciar agentes) e quais pastas vê, e clique em Autorizar. Nada de copiar chave; revogue quando quiser em **Conexões**, no menu do usuário.

**ChatGPT**: *Plugins → criar* (modo desenvolvedor) com a URL do servidor `https://seu-dominio/mcp` e autenticação **OAuth**; o ChatGPT se registra sozinho e abre a mesma tela Autorizar.

**Cursor / VS Code**: adicione `https://seu-dominio/mcp` como servidor MCP HTTP; o editor abre o navegador para autorizar.

<details>
<summary>Quais clientes conseguem conectar por OAuth?</summary>

Qualquer cliente pode se registrar sozinho (registro dinâmico), mas só se devolver a pessoa para um endereço confiável: `https` em `OAUTH_REDIRECT_ALLOWLIST` (padrão `claude.ai, claude.com, chatgpt.com, openai.com, vscode.dev, mistral.ai`, subdomínios inclusos), um esquema de app nativo em `OAUTH_REDIRECT_SCHEMES` (padrão `cursor, vscode, vscode-insiders`) ou `http://localhost`. Se um cliente falhar com "configurações rejeitadas", o log do servidor mostra `oauth: registro recusado (redirect fora da allowlist): [...]`: some esse host (ou esquema) à variável e reinicie. Definir a variável **substitui** a lista padrão, então repita os que ainda quiser.
</details>

**Claude Code**

```bash
# OAuth: abre o navegador para autorizar (se não abrir, rode /mcp dentro do Claude Code)
claude mcp add --transport http concilium https://seu-dominio/mcp

# ou com chave de API
claude mcp add --transport http concilium http://localhost:8000/mcp \
  --header "Authorization: Bearer kb_sk_SUA_CHAVE"
```

O **Claude Desktop** e outros clientes locais podem rodar o servidor via stdio: `uv run mcp-rag-api stdio` (a chave vem do `KB_API_KEY`).

**Seus próprios agentes** (Claude Agent SDK ou qualquer cliente MCP) podem apontar para `https://seu-dominio/mcp` com o header `Authorization: Bearer`. O resto pode usar a API REST, documentada em `/dash/docs` (exige login da dashboard).

Depois é só conversar com o Claude:

> Crie uma coleção chamada "manual" e adicione nossa política de reembolso: o cliente pode pedir reembolso em até 30 dias.
>
> Qual é o prazo de reembolso? Cite a fonte.
>
> Cadastre um agente de suporte que só usa a coleção "manual" e nunca promete reembolso sem consultar a política.

## Menos contexto em vários projetos

Cuida de vários projetos? Não carregue um `AGENTS.md` grande em todo chat. Mantenha uma nota curta por pasta principal como **resumo do projeto**, e o [plugin do Claude Code](integrations/claude-code/README.md) injeta só esse resumo (no máximo ~800 tokens) no início da sessão, de acordo com o repositório em que você está:

```text
/plugin marketplace add concilium-mcp/web-server
/plugin install concilium@concilium
/concilium-init
```

| Comando | O que faz |
|---|---|
| `/concilium-init` | Liga o repositório a um projeto do Concilium: grava o `.concilium.json` (sem segredos) e oferece um `CLAUDE.md` mínimo. Se o projeto ainda não tem resumo, oferece rodar o `/concilium-brief`. |
| `/concilium-brief` | Rascunha o resumo a partir do repositório (README, `CLAUDE.md`/`AGENTS.md`, pastas, commits recentes) e das notas que já existem, mostra para você e só salva depois da sua aprovação. Rode de novo quando o projeto mudar: ele atualiza a mesma nota. |

Quem escreve o resumo? Você escolhe: deixa o `/concilium-brief` rascunhar para você aprovar, ou escreve a nota e marca com o botão de alfinete (**Usar como resumo do projeto**).

O resto vem sob demanda: `search_knowledge` devolve um trecho curto por documento, e `get_document` lê documento grande por seção. Clientes sem hooks usam a tool `get_project_brief`, e o `load_agent` já traz o resumo do projeto do agente. Agentes de desenvolvimento também podem se conectar em `/mcp?tools=dev`, uma lista curta com as 23 tools do dia a dia. O Painel mostra o gasto real de tokens de cada sessão.

## Quadros para agentes trabalhando em paralelo

Cada pasta pode ter **quadros Kanban** (um por projeto), com as colunas que você digitar. Os agentes quebram o trabalho em cartões com checklist, **pegam** um cartão para a sua sessão (posse de 2 horas renovada a cada atualização, para duas sessões nunca trabalharem no mesmo cartão), anotam worktree, branch, MR e CI, marcam o checklist e movem o cartão para revisão ou feito. A sessão que para no meio solta o cartão com o próximo passo, e a seguinte continua dali. O plugin do Claude Code mostra os seus cartões do repositório no início da sessão.

Toda mudança vai para um **log de auditoria só de acréscimo** (quem, de qual cliente e sessão, quando e o que mudou, antes → depois), consultável pela tool `board_log`. Tools: `list_boards`, `get_board`, `create_board`, `my_work`, `create_card`, `start_card`, `update_card`, `check_item`, `log_card`, `release_card`, `submit_card`, `finish_card`, `search_cards` e outras; REST em `/boards` e `/cards`.

Já usa o Trello? Conecte em **Integrações** para importar um quadro (colunas, etiquetas, prazos e checklists) e espelhar as mudanças dos cartões de volta para o Trello.

## Como funciona

```mermaid
flowchart LR
    A["Claude Code / Desktop<br/>seus próprios agentes"] -- "MCP (HTTP ou stdio)" --> S
    B["Scripts e integrações"] -- "API REST" --> S
    T["Seu time"] -- "Dashboard web" --> S
    S["Concilium<br/>FastAPI + servidor MCP"] --> P[("PostgreSQL<br/>+ pgvector")]
    S --> E["Embeddings<br/>Voyage · OpenAI · Hugging Face · local"]
```

| Grupo de tools MCP | Tools |
|---|---|
| Base de conhecimento | `search_knowledge`, `get_document`, `list_documents`, `add_document`, `update_document`, `edit_document`, `upsert_document`, `archive_document`, `document_history`, coleções |
| Links | `get_related`, `link_documents`, `unlink_documents`, além de `[[Título]]` no conteúdo |
| Agente (sobre si mesmo) | `load_agent`, `recall`, `remember`, `forget`, `save_session`, `upsert_task`, `propose_agent_update`, … |
| Gestão | `create_agent`, `update_agent`, `set_agent_autonomy`, `review_agent_update`, `issue_agent_key`, … |

Prompts: `design_agent`, `start_as_agent`, `answer_with_sources`, `save_learning`.

## Documentação

- **[Guia completo](docs/guide.pt-BR.md)**: instalação, todas as tools MCP, escopos, exemplos REST, manutenção, problemas comuns e deploy em produção
- Documentação interativa da API REST: `http://localhost:8000/dash/docs` (atrás do login da dashboard)
- Arquitetura e decisões: [PLANO.md](PLANO.md)

## Perguntas frequentes

**O Concilium é uma alternativa ao Obsidian?**
Sim, para times. Você tem pastas, Markdown, `[[wikilinks]]`, backlinks e visão em grafo no navegador. Toda nota também pode ser buscada por agentes de IA via MCP, com busca semântica, versionamento e controle de acesso. Ele não substitui um vault pessoal offline: é uma base de conhecimento compartilhada entre pessoas e agentes.

**Dá para usar no lugar do Notion como wiki do time?**
Para o conhecimento que os agentes precisam usar, dá: perfis de cliente, playbooks, runbooks, documentação de produto. O foco do Concilium são notas, busca, agentes e os quadros em que eles trabalham, e não bancos de dados ou edição simultânea em tempo real.

**Consigo importar meu vault do Obsidian ou arquivos Markdown?**
Envie pela API REST (`PUT /documents/upsert`) ou peça ao Claude para adicionar via MCP, e depois rode `uv run mcp-rag-api relink` para resolver todos os `[[wikilinks]]`. Ainda não existe um importador de um clique.

**O Concilium reduz o gasto de tokens?**
Sozinho, não, e a gente mede em vez de prometer. Conectar o servidor MCP tem um custo fixo pequeno (cerca de 1.200 tokens por sessão do Claude Code com `?tools=dev`), e as respostas são curtas: um trecho por busca, documento grande por seção, um resumo do projeto de ~800 tokens no lugar de um `AGENTS.md` grande. O ganho é de acerto e continuidade: os agentes usam as decisões e os procedimentos atuais e retomam o trabalho de onde a última sessão parou. O Painel mostra o gasto real para você conferir nos seus projetos.

**Funciona com ChatGPT, Cursor ou outras ferramentas de LLM?**
Qualquer cliente que fale o **Model Context Protocol** consegue se conectar. O resto pode usar a API REST. Os embeddings não dependem do modelo de chat.

**O Concilium é open source?**
Sim. O Concilium é distribuído sob a [Licença Apache 2.0](LICENSE): você pode usar, modificar e hospedar, inclusive para fins comerciais.

**Meus dados ficam privados?**
O Concilium é self-hosted: notas, vetores e memórias dos agentes ficam no seu próprio PostgreSQL. Com o provedor de embeddings `local`, nenhum texto sai do seu servidor.

**Quais modelos de embedding são suportados?**
Voyage AI (`voyage-3.5`), OpenAI (`text-embedding-3-small`), Hugging Face Inference (`BAAI/bge-m3`) e `BAAI/bge-m3` local via sentence-transformers. Todos usam 1024 dimensões.

## Segurança

Achou uma vulnerabilidade? Relate em privado — veja o [SECURITY.md](SECURITY.md).

## Licença

O Concilium é open source, sob a [Licença Apache 2.0](LICENSE).

## Stack

Python 3.12 · FastAPI · MCP Python SDK · asyncpg com SQL puro · PostgreSQL 16 + pgvector · dashboard em JavaScript puro (sem build) com Toast UI Editor e force-graph · uv · pytest · ruff.

---

<p align="center">
  <sub>Concilium: base de conhecimento open source e compartilhada, segundo cérebro e memória RAG para times e seus agentes de IA.</sub>
</p>
