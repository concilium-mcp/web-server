<p align="center">
  <img src="src/mcp_rag_api/static/brand/logo.svg" alt="Logo de Concilium" width="96" />
</p>

<h1 align="center">Concilium</h1>

<p align="center">
  <strong>La base de conocimiento open source y self-hosted para agentes de IA.</strong><br />
  Un espacio de notas para el equipo, como Obsidian o Notion, que Claude y tus propios agentes pueden buscar, leer y escribir vía MCP.
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.pt-BR.md">Português</a> · <strong>Español</strong>
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white" />
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" />
  <img alt="PostgreSQL + pgvector" src="https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white" />
  <img alt="Model Context Protocol" src="https://img.shields.io/badge/MCP-server-D97757" />
  <img alt="Licencia: Apache 2.0" src="https://img.shields.io/badge/licencia-Apache%202.0-blue" />
  <img alt="Self-hosted" src="https://img.shields.io/badge/self--hosted-s%C3%AD-2E8540" />
</p>

<p align="center">
  <img src="docs/assets/notes-dark.png" alt="Espacio de notas de Concilium: carpetas, editor Markdown, wikilinks y retroenlaces" width="900" />
</p>

---

## ¿Por qué Concilium?

Herramientas como **Obsidian**, **Notion** y **Logseq** son excelentes para las personas. Los agentes de IA, en cambio, necesitan más que una carpeta de archivos Markdown. Necesitan una búsqueda que entienda el significado, una forma segura de escribir de vuelta y una memoria que pase de un chat al siguiente.

**Concilium es un backend de RAG de verdad, no un vault de Obsidian con archivos `.md`.** Tu equipo escribe notas en un espacio web limpio. Cada nota se divide en fragmentos, se vectoriza y se indexa al guardar. Cualquier agente conectado vía **Model Context Protocol (MCP)** o por la API REST puede consultar, insertar y actualizar ese conocimiento, con control de versiones y detección de duplicados incluidos.

Los agentes también tienen un hogar: perfil (system prompt), memoria persistente, resúmenes de sesión y tareas, todo guardado en la base de datos. Un chat nuevo carga ese contexto y **continúa donde lo dejó el anterior**.

Lo que aporta Concilium es **el contexto correcto**, no una factura menor. En nuestra propia prueba (cinco preguntas reales sobre este proyecto, Claude Code con y sin Concilium), conectarlo sumó unos 1.200 tokens por sesión y ~9% al costo. A cambio, el agente siguió el procedimiento de despliegue vigente; el agente sin él leyó un `AGENTS.md` desactualizado y se equivocó. Cuando la respuesta está en el código, leer el archivo funciona igual; Concilium compensa en lo que el código no dice: decisiones, historial, procedimientos, el trabajo en curso.

## Funcionalidades

**📝 Espacio de notas del equipo**
- Carpetas anidadas sin límite de profundidad (como en Notion), editor visual con pestaña Markdown, etiquetas y plantillas de nota
- `[[Wikilinks]]` y retroenlaces, al estilo de Obsidian. Los enlaces a notas que aún no existen se conectan solos cuando la nota se crea
- **Importación de vaults de Obsidian**: sube el `.zip` desde el panel y sigue el progreso en tiempo real — las carpetas se convierten en colecciones, las notas en documentos completamente vectorizados, y re-importar actualiza en lugar de duplicar
- Historial de versiones con restauración, detección de conflictos y borradores locales, para que no se pierda nada

**🔎 RAG de verdad para agentes**
- Búsqueda híbrida (**semántica + texto completo**) en PostgreSQL + pgvector
- **Respuestas que ahorran tokens**: por defecto, un fragmento corto por documento (~65% menos tokens por búsqueda que devolver los fragmentos completos), y los documentos grandes se leen por sección (`outline`, `section`, `max_tokens`) en lugar de enteros
- División automática en fragmentos, control de versiones y **aviso de duplicados** antes de insertar
- Upsert por id externo, para sincronizar con un CRM, un sitio de documentación o cualquier otro sistema

**🤖 Registro de agentes con memoria**
- Perfiles de agente con system prompt, alcances y las colecciones a las que cada uno puede acceder
- Memorias persistentes, resúmenes de sesión y tareas: `load_agent` lo restaura todo en un chat nuevo
- Gobernanza con humanos en el circuito: el agente **propone** cambios en su perfil, las personas los aprueban y la autonomía (opcional, por agente) solo cubre ajustes simples de configuración de número o sí/no (instrucciones y descripción siempre pasan por una persona)

**🕸️ Grafo de conocimiento**
- Grafo interactivo con enlaces explícitos y aristas de similitud semántica
- Filtro por colección, umbral de similitud o nivel de documento/fragmento, y conexión de documentos con clics

**🔐 Hecho para equipos**
- **Gasto real de las sesiones** en el Panel: el plugin de Claude Code envía el uso real de tokens de cada sesión (solo contadores, nunca prompts ni código), por proyecto y por tarjeta del tablero, con las sesiones con y sin Concilium lado a lado
- **Medidor de contexto**: por proyecto y por agente, cuánto texto recibieron los agentes frente a los documentos completos detrás de las respuestas (estimación, indicada como tal; solo se guardan contadores diarios)
- Panel con métricas de uso, probador de búsqueda RAG, claves de API con alcances y roles de usuario (lector, editor, admin)
- Tema claro y oscuro, con la interfaz en **inglés, portugués y español**
- Registro de auditoría de cada escritura, además de una API REST con documentación OpenAPI interactiva

**🔌 Embeddings intercambiables**
- Voyage AI, OpenAI, Hugging Face Inference (BAAI/bge-m3) o un modelo 100% local, todos con 1024 dimensiones
- ¿Cambiaste de proveedor? Un solo comando `reindex` recalcula todos los vectores

## Capturas

| Panel | Grafo de conocimiento |
|---|---|
| <img src="docs/assets/overview-light.png" alt="Panel de Concilium con gráficos de actividad y salud de la base" /> | <img src="docs/assets/graph-dark.png" alt="Grafo interactivo de Concilium con enlaces explícitos y similitud semántica" /> |

## Concilium vs. Obsidian, Notion y bases de datos vectoriales

| | **Concilium** | Obsidian | Notion | Solo base vectorial |
|---|:---:|:---:|:---:|:---:|
| Notas del equipo con Markdown y `[[wikilinks]]` | ✅ | ✅ | ≈ (enlaces y menciones) | ❌ |
| Búsqueda híbrida semántica + texto completo nativa | ✅ | ❌ (plugins) | ≈ (Notion AI) | ≈ (solo semántica) |
| Servidor MCP para Claude y otros agentes | ✅ nativo | ≈ (plugins de la comunidad) | ✅ (alojado) | ❌ |
| Los agentes **escriben de vuelta** con versiones y control de duplicados | ✅ | ❌ | ≈ | ❌ |
| Memoria, sesiones y tareas de agentes | ✅ | ❌ | ❌ | ❌ |
| Aprobación humana de los cambios de los agentes | ✅ | ❌ | ❌ | ❌ |
| Self-hosted en tu propio PostgreSQL | ✅ | ✅ (archivos locales) | ❌ | ✅ |

<sub>La comparación considera las funcionalidades nativas. Los plugins e integraciones pueden añadir más a cada herramienta.</sub>

**Elige Concilium** si tu equipo busca una **alternativa open source a Obsidian o a Notion** pensada desde el primer día para **agentes de IA y RAG**: un único lugar donde las personas escriben y los agentes leen, buscan y aprenden.

## Inicio rápido

### Un comando (Docker)

En cualquier servidor Linux con Docker:

```bash
curl -fsSL https://raw.githubusercontent.com/concilium-mcp/web-server/main/deploy/install.sh | sh
```

Descarga el compose en `~/concilium`, genera la contraseña de la base, levanta la app y un Postgres con pgvector y muestra un enlace a `/setup`. Ábrelo en el navegador: creas la cuenta de administrador, eliges el proveedor de embeddings (Hugging Face, tu propio servidor, Voyage u OpenAI; la clave se prueba antes de guardarla) y eliges la IA que vas a conectar: Claude, ChatGPT, Codex, Cursor, VS Code, Gemini CLI, Cline, Roo, Zed, LM Studio, Le Chat, n8n, Goose, opencode o cualquier otra que hable MCP. Sin `.env` que editar y sin CLI. Ejecuta el mismo comando otra vez para actualizar.

Puedes cambiar el proveedor después en **menú de usuario → Configuración**, con barra de progreso de la reindexación.

**Embeddings gratis en tu máquina.** Con 5 GB de RAM libres (8 GB en total con Concilium y la base de datos), 2 núcleos y unos 6 GB de disco en un procesador x86_64, ejecuta:

```bash
curl -fsSL https://raw.githubusercontent.com/concilium-mcp/web-server/main/deploy/install-embeddings.sh | sh
```

Revisa la RAM y el disco, levanta [text-embeddings-inference](https://github.com/huggingface/text-embeddings-inference) con el mismo modelo bge-m3 de Hugging Face y muestra la dirección. En la misma máquina que Concilium queda solo en la red interna: elige **Tu servidor** y usa `http://embeddings`. En otra máquina genera una clave y abre el puerto 8080 (protégelo con firewall o VPN). Como el modelo es el mismo, cambiar entre Hugging Face y tu servidor no requiere reindexar.

### Desde el código

**Requisitos:** Python 3.11+, [uv](https://docs.astral.sh/uv/) y PostgreSQL 16 con la extensión [pgvector](https://github.com/pgvector/pgvector).

```bash
# 1. PostgreSQL con pgvector (sáltalo si ya tienes uno)
docker run -d --name concilium-db -p 5432:5432 \
  -e POSTGRES_USER=user -e POSTGRES_PASSWORD=change-me -e POSTGRES_DB=kb \
  pgvector/pgvector:pg16

# 2. Instalar
git clone https://github.com/concilium-mcp/web-server.git concilium
cd concilium
uv sync
cp .env.example .env   # define DATABASE_URL, EMBEDDING_PROVIDER y la clave del proveedor

# 3. Ejecutar (las tablas se crean en el primer arranque)
uv run mcp-rag-api serve            # http://localhost:8000

# 4. Crear el primer usuario del panel y abrir http://localhost:8000/dashboard
uv run mcp-rag-api create-user --username tu --role admin

# 5. Crear una clave de API admin para tus agentes (se muestra una sola vez)
uv run mcp-rag-api create-key --label yo --scopes admin
```

**Autenticación en dos pasos**: cada persona la activa en *menú del usuario → Seguridad (2FA)* con Google Authenticator, Authy, 1Password u otra app TOTP, y guarda los códigos de recuperación. ¿Perdió el móvil y los códigos? Un admin la restablece en **Usuarios**, o por la CLI: `uv run mcp-rag-api reset-2fa --username tu`. Para guardar cifrados en la base los secretos del 2FA, define `DASH_TOTP_ENCRYPTION_KEY` (opcional; mira el `.env.example`).

**¿Prefieres Docker?** Se publica una imagen pública (linux/amd64 y arm64) con cada cambio en `main`: `ghcr.io/concilium-mcp/web-server`, tags `latest` y `sha-<commit>`. Pasa las mismas variables de `.env.example` con `-e` o `--env-file`:

```bash
docker run -d --name concilium -p 8000:8000 \
  --add-host=host.docker.internal:host-gateway \
  -e DATABASE_URL=postgresql://user:change-me@host.docker.internal:5432/kb \
  -e EMBEDDING_PROVIDER=voyage -e VOYAGE_API_KEY=your-key \
  ghcr.io/concilium-mcp/web-server:latest
docker exec -it concilium mcp-rag-api create-user --username you --role admin
```

Coolify, Dokploy, Railway, Kubernetes y más: consulta la **[guía de despliegue](docs/deploy.md)** (en inglés). Para construirla tú mismo, `Dockerfile.coolify` es la misma imagen de producción. `docker-compose.yml` es un ejemplo que ejecuta la API junto a un contenedor Postgres ya existente (red externa `db_network`).

## Conecta tus agentes

**Claude (claude.ai, Desktop, móvil)**: *Configuración → Conectores → Agregar conector personalizado* con `https://tu-dominio/mcp`. Claude abre la pantalla **Autorizar** de Concilium: inicia sesión con tu cuenta del dashboard, marca lo que puede hacer (consultar, escribir, gestionar agentes) y qué carpetas ve, y haz clic en Autorizar. Sin copiar claves; revoca cuando quieras en **Conexiones**, en el menú de usuario.

**ChatGPT**: *Plugins → crear* (modo desarrollador) con la URL del servidor `https://tu-dominio/mcp` y autenticación **OAuth**; ChatGPT se registra solo y abre la misma pantalla Autorizar.

**Cursor / VS Code**: agrega `https://tu-dominio/mcp` como servidor MCP HTTP; el editor abre el navegador para autorizar.

<details>
<summary>¿Qué clientes pueden conectarse por OAuth?</summary>

Cualquier cliente puede registrarse solo (registro dinámico), pero solo si devuelve a la persona a una dirección de confianza: `https` en `OAUTH_REDIRECT_ALLOWLIST` (por defecto `claude.ai, claude.com, chatgpt.com, openai.com, vscode.dev, mistral.ai`, subdominios incluidos), un esquema de app nativa en `OAUTH_REDIRECT_SCHEMES` (por defecto `cursor, vscode, vscode-insiders`) o `http://localhost`. Si un cliente falla con "configuración rechazada", el log del servidor muestra `oauth: registro recusado (redirect fora da allowlist): [...]`: agrega ese host (o esquema) a la variable y reinicia. Definir la variable **reemplaza** la lista por defecto, así que repite los que aún necesites.
</details>

**Claude Code**

```bash
# OAuth: abre el navegador para autorizar (si no se abre, ejecuta /mcp dentro de Claude Code)
claude mcp add --transport http concilium https://tu-dominio/mcp

# o con una clave de API
claude mcp add --transport http concilium http://localhost:8000/mcp \
  --header "Authorization: Bearer kb_sk_TU_CLAVE"
```

**Claude Desktop** y otros clientes locales pueden ejecutar el servidor por stdio: `uv run mcp-rag-api stdio` (la clave se lee de `KB_API_KEY`).

**Tus propios agentes** (Claude Agent SDK o cualquier cliente MCP) pueden apuntar a `https://tu-dominio/mcp` con la cabecera `Authorization: Bearer`. Todo lo demás puede usar la API REST, documentada en `/dash/docs` (requiere inicio de sesión en la dashboard).

Después, solo habla con Claude:

> Crea una colección llamada "manual" y añade nuestra política de reembolso: el cliente puede pedir un reembolso hasta 30 días después de la compra.
>
> ¿Cuál es el plazo de reembolso? Cita la fuente.
>
> Registra un agente de soporte que solo use la colección "manual" y nunca prometa reembolsos sin consultar la política.

## Menos contexto en varios proyectos

¿Trabajas en varios proyectos? No cargues un `AGENTS.md` grande en cada chat. Mantén una nota corta por carpeta principal como **resumen del proyecto**, y el [plugin de Claude Code](integrations/claude-code/README.md) inyecta solo ese resumen (como máximo ~800 tokens) al iniciar la sesión, según el repositorio en el que estés:

```text
/plugin marketplace add concilium-mcp/web-server
/plugin install concilium@concilium
/concilium-init
```

| Comando | Qué hace |
|---|---|
| `/concilium-init` | Conecta el repositorio a un proyecto de Concilium: escribe `.concilium.json` (sin secretos) y ofrece un `CLAUDE.md` mínimo. Si el proyecto aún no tiene resumen, ofrece ejecutar `/concilium-brief`. |
| `/concilium-brief` | Redacta el resumen a partir del repositorio (README, `CLAUDE.md`/`AGENTS.md`, carpetas, commits recientes) y de las notas que ya existen, te lo muestra y solo lo guarda cuando lo apruebas. Ejecútalo de nuevo cuando el proyecto cambie: actualiza la misma nota. |

¿Quién escribe el resumen? Tú eliges: deja que `/concilium-brief` lo redacte para que lo apruebes, o escribe la nota y márcala con el botón de chincheta (**Usar como resumen del proyecto**).

El resto llega bajo demanda: `search_knowledge` devuelve un fragmento corto por documento y `get_document` lee los documentos grandes por sección. Los clientes sin hooks usan la herramienta `get_project_brief`, y `load_agent` ya incluye el resumen del proyecto del agente. Los agentes de desarrollo también pueden conectarse a `/mcp?tools=dev`, una lista corta con las 23 herramientas del día a día. El Panel muestra el gasto real de tokens de cada sesión.

## Tableros para agentes que trabajan en paralelo

Cada carpeta puede tener **tableros Kanban** (uno por proyecto), con las columnas que escribas. Los agentes dividen el trabajo en tarjetas con checklist, **toman** una tarjeta para su sesión (reserva de 2 horas renovada en cada actualización, para que dos sesiones nunca trabajen en la misma tarjeta), anotan worktree, rama, merge request y CI, marcan el checklist y mueven la tarjeta a revisión o hecho. La sesión que se detiene a mitad suelta la tarjeta con el próximo paso, y la siguiente sigue desde ahí. El plugin de Claude Code muestra tus tarjetas del repositorio al iniciar la sesión.

Cada cambio queda en un **registro de auditoría solo de inserción** (quién, desde qué cliente y sesión, cuándo y qué cambió, antes → después), consultable con la herramienta `board_log`. Herramientas: `list_boards`, `get_board`, `create_board`, `my_work`, `create_card`, `start_card`, `update_card`, `check_item`, `log_card`, `release_card`, `submit_card`, `finish_card`, `search_cards` y más; REST en `/boards` y `/cards`.

¿Ya usas Trello? Conéctalo en **Integraciones** para importar un tablero (columnas, etiquetas, fechas y checklists) y reflejar los cambios de las tarjetas de vuelta en Trello.

## Cómo funciona

```mermaid
flowchart LR
    A["Claude Code / Desktop<br/>tus propios agentes"] -- "MCP (HTTP o stdio)" --> S
    B["Scripts e integraciones"] -- "API REST" --> S
    T["Tu equipo"] -- "Panel web" --> S
    S["Concilium<br/>FastAPI + servidor MCP"] --> P[("PostgreSQL<br/>+ pgvector")]
    S --> E["Embeddings<br/>Voyage · OpenAI · Hugging Face · local"]
```

| Grupo de tools MCP | Tools |
|---|---|
| Base de conocimiento | `search_knowledge`, `get_document`, `list_documents`, `add_document`, `update_document`, `edit_document`, `upsert_document`, `archive_document`, `document_history`, colecciones |
| Enlaces | `get_related`, `link_documents`, `unlink_documents`, además de `[[Título]]` en el contenido |
| Agente (sobre sí mismo) | `load_agent`, `recall`, `remember`, `forget`, `save_session`, `upsert_task`, `propose_agent_update`, … |
| Gestión | `create_agent`, `update_agent`, `set_agent_autonomy`, `review_agent_update`, `issue_agent_key`, … |

Prompts: `design_agent`, `start_as_agent`, `answer_with_sources`, `save_learning`.

## Documentación

- **[Guía completa](docs/guide.pt-BR.md)** (por ahora en portugués): instalación, todas las tools MCP, alcances, ejemplos REST, mantenimiento, solución de problemas y despliegue en producción
- Documentación interactiva de la API REST: `http://localhost:8000/dash/docs` (detrás del inicio de sesión de la dashboard)
- Arquitectura y decisiones: [PLANO.md](PLANO.md)

## Preguntas frecuentes

**¿Concilium es una alternativa a Obsidian?**
Sí, para equipos. Tienes carpetas, Markdown, `[[wikilinks]]`, retroenlaces y vista de grafo en el navegador. Además, los agentes de IA pueden buscar en cada nota vía MCP, con búsqueda semántica, control de versiones y control de acceso. No reemplaza un vault personal sin conexión: es una base de conocimiento compartida entre personas y agentes.

**¿Puede reemplazar a Notion como wiki del equipo?**
Para el conocimiento que los agentes necesitan usar, sí: perfiles de clientes, playbooks, runbooks, documentación de producto. Concilium se centra en notas, búsqueda, agentes y los tableros en los que trabajan, no en bases de datos ni edición simultánea en tiempo real.

**¿Puedo importar mi vault de Obsidian o archivos Markdown?**
Envíalos por la API REST (`PUT /documents/upsert`) o pide a Claude que los añada vía MCP, y luego ejecuta `uv run mcp-rag-api relink` para resolver todos los `[[wikilinks]]`. Todavía no hay un importador de un clic.

**¿Concilium reduce el gasto de tokens?**
Por sí solo, no, y lo medimos en lugar de prometerlo. Conectar el servidor MCP tiene un costo fijo pequeño (unos 1.200 tokens por sesión de Claude Code con `?tools=dev`), y las respuestas son cortas: un fragmento por búsqueda, documentos grandes por sección, un resumen del proyecto de ~800 tokens en lugar de un `AGENTS.md` grande. Lo que ganas es precisión y continuidad: los agentes usan las decisiones y procedimientos vigentes y retoman el trabajo donde lo dejó la última sesión. El Panel muestra el gasto real para que lo compruebes en tus proyectos.

**¿Funciona con ChatGPT, Cursor u otras herramientas de LLM?**
Cualquier cliente que hable el **Model Context Protocol** puede conectarse. Lo demás puede usar la API REST. Los embeddings no dependen del modelo de chat.

**¿Concilium es open source?**
Sí. Concilium se distribuye bajo la [Licencia Apache 2.0](LICENSE): puedes usarlo, modificarlo y alojarlo tú mismo, incluso con fines comerciales.

**¿Mis datos son privados?**
Concilium es self-hosted: notas, vectores y memorias de los agentes viven en tu propio PostgreSQL. Con el proveedor de embeddings `local`, ningún texto sale de tu servidor.

**¿Qué modelos de embeddings se admiten?**
Voyage AI (`voyage-3.5`), OpenAI (`text-embedding-3-small`), Hugging Face Inference (`BAAI/bge-m3`) y `BAAI/bge-m3` local vía sentence-transformers. Todos usan 1024 dimensiones.

## Seguridad

¿Encontraste una vulnerabilidad? Repórtala en privado — mira [SECURITY.md](SECURITY.md).

## Licencia

Concilium es open source, bajo la [Licencia Apache 2.0](LICENSE).

## Stack

Python 3.12 · FastAPI · MCP Python SDK · asyncpg con SQL puro · PostgreSQL 16 + pgvector · panel en JavaScript puro (sin build) con Toast UI Editor y force-graph · uv · pytest · ruff.

---

<p align="center">
  <sub>Concilium: base de conocimiento open source y compartida, segundo cerebro y memoria RAG para equipos y sus agentes de IA.</sub>
</p>
