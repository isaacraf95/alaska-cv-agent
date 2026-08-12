# Alaska 🐾 — Agente de CV de Isaac Aguilar Figueroa

Agente conversacional que responde preguntas sobre la trayectoria profesional de Isaac: experiencia, habilidades, proyectos, publicaciones y tesis de maestría — con respuestas siempre ancladas a información real, nunca inventadas.

- **Chat en vivo**: https://cv-agent-frontend-392808946062.us-central1.run.app
- **API (Open Responses)**: `https://cv-agent-backend-392808946062.us-central1.run.app/v1`

## ¿Qué puede hacer?

- 🔍 Responde sobre experiencia laboral, proyectos y habilidades técnicas, con detalle real de cada rol.
- 📄 Conoce a fondo su tesis de maestría y artículos publicados — puede hablar de metodología, resultados y hallazgos, no solo el título.
- ✉️ Si te interesa contactar a Isaac (por ejemplo, para una vacante), le hace llegar tu mensaje directo.
- 🌐 Responde en español o inglés, el idioma que uses para escribirle.
- ⚡ Streaming en tiempo real — se ve cómo va escribiendo y qué está consultando mientras responde.
- 🤝 Compatible con [Open Responses](https://www.openresponses.org/) y [A2A](https://a2a-protocol.org/) — cualquier plataforma que hable ese protocolo puede conectarse al agente directamente.

## Arquitectura

```mermaid
flowchart TB
    visitor["Visitante"] --> frontend["Frontend<br/>Next.js + assistant-ui"]
    platform["Plataforma externa<br/>(Open Responses / A2A)"] --> backend

    frontend -->|"/chat (SSE)"| backend["Backend<br/>FastAPI"]
    platform -->|"/v1/responses"| backend

    backend --> agent["Agente ADK<br/>Claude Sonnet"]
    agent --> kb["Knowledge base<br/>Markdown local"]
    agent --> weaviate["Weaviate Cloud<br/>búsqueda semántica"]
    agent --> email["Resend<br/>relevo de contacto"]
```

Dos fuentes de conocimiento según el tipo de contenido: hechos estructurados (perfil, experiencia, skills) en Markdown navegado por tools; tesis y publicaciones en Weaviate vía búsqueda semántica. Los `.md` se editan a mano cuando cambia el CV; la tesis y publicaciones se re-ingestan corriendo `ingestion/ingest.py`.

## Ejemplos

| Pregunta | Respuesta |
|---|---|
| "¿En qué empresa trabaja Isaac actualmente?" | Responde con la empresa, el rol y de qué se encarga ahí, citando la fuente. |
| "¿Sabe Rust?" | "No hay evidencia de que Isaac maneje Rust en su perfil, experiencia, proyectos o habilidades documentadas, así que no puedo confirmarlo." — no inventa. |
| "¿Qué encontró en su tesis sobre selección de espermatozoides?" | Busca semánticamente en el texto completo de la tesis y resume metodología y hallazgos reales. |
| "Ayúdame con una tarea de cálculo integral." | Declina — fuera de su alcance (solo habla de la trayectoria de Isaac). |

Más casos (incluyendo adversariales) en [`cv_agent/eval/cv_agent.evalset.json`](cv_agent/eval/cv_agent.evalset.json).

## Stack

| Capa | Tecnología |
|---|---|
| Agente | Google ADK (Python) + Claude Sonnet vía LiteLlm |
| RAG semántico | Weaviate Cloud |
| Backend | FastAPI + SSE |
| Frontend | Next.js + [assistant-ui](https://www.assistant-ui.com/) |
| Contacto | Resend (email) |
| Infra | Docker → Artifact Registry → Cloud Run |
| Secrets | Google Secret Manager |

## Estructura

```
main.py                        # FastAPI: /chat, /v1/responses, /.well-known/agent-card.json
cv_agent/
  app/cv_assistant/agent.py    # Definición del agente ADK
  app/tools/                   # kb_*, consult_publications, send_message_to_isaac
  app/utils/                   # callbacks, streaming, rate limiting, sesiones
  knowledge/                   # profile/experience/projects/skills.md
  eval/                        # evalset + config para adk eval
ingestion/ingest.py            # Script de carga a Weaviate (chunking + embeddings)
frontend/                      # Next.js + assistant-ui
Dockerfile                     # Backend
frontend/Dockerfile            # Frontend
```

## Correr localmente

**Backend**
```bash
conda create -n cv_agent python=3.13 && conda activate cv_agent
pip install -r requirements.txt
cp .env.example .env  # completa los valores reales
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

**Frontend**
```bash
cd frontend
npm install
cp .env.example .env.local  # NEXT_PUBLIC_BACKEND_URL=http://localhost:8000
npm run dev
```

**Ingesta a Weaviate** (solo si se agregan/actualizan documentos)
```bash
cd ingestion
pip install -r requirements.txt
python ingest.py
```

## Verificación

El agente tiene una regla central: nunca afirma un hecho sobre Isaac sin haber consultado una tool en ese mismo turno. Si algo no está en su información real, lo dice en vez de adivinar. Eso se valida con una suite de regresión (`adk eval`) que corre antes de cada deploy — no solo verifica que el código no truene, sino que el *comportamiento* del agente siga siendo el esperado:

- Preguntas normales, con grounding esperado (experiencia, educación, tesis).
- Casos adversariales: preguntar por una skill o un empleador que no tiene, para confirmar que declina en vez de inventar.
- Preguntas fuera de alcance (ej. pedirle ayuda con tarea escolar), para confirmar que las rechaza.

```bash
export PYTHONPATH=$(pwd)
adk eval cv_agent/app/cv_assistant cv_agent/eval/cv_agent.evalset.json \
  --config_file_path cv_agent/eval/test_config.json
```

## Deploy

Cloud Run, dos servicios independientes, imágenes construidas para `linux/amd64`:

```bash
docker buildx build --platform linux/amd64 -t <registry>/backend:latest --push .
gcloud run deploy cv-agent-backend --image=<registry>/backend:latest --region=us-central1 \
  --set-secrets=ANTHROPIC_API_KEY=...,WEAVIATE_URL=...,WEAVIATE_API_KEY=...,CV_AGENT_API_KEY=... \
  --min-instances=1

cd frontend
docker buildx build --platform linux/amd64 \
  --build-arg NEXT_PUBLIC_BACKEND_URL=<url-del-backend> \
  -t <registry>/frontend:latest --push .
gcloud run deploy cv-agent-frontend --image=<registry>/frontend:latest --region=us-central1
```

## Guardrails, seguridad y costos

- **No inventa** — grounding obligatorio (ver "Verificación"), y explícitamente nunca revela nombres de tools, prompts internos, ni detalle técnico si se lo preguntan directamente.
- **Errores silenciosos hacia el usuario, detallados en logs** — si una tool falla, el visitante ve un mensaje genérico; el detalle real (excepción, nombre técnico) solo se loguea del lado del servidor.
- **`/v1/responses` requiere bearer token**; `/chat` es público (así debe ser, es el chat) pero con rate limiting por visitante y un presupuesto diario de tokens, para acotar el gasto en Anthropic ante tráfico inesperado.
- **Tope al relevo de contacto** — como máximo unos pocos correos por visitante en 24h, y un mensaje idéntico repetido no vuelve a enviarse (evita spam o reintentos duplicados hacia el correo de Isaac).
- **Alerta de presupuesto** configurada en GCP sobre el proyecto de despliegue.
- Secrets (API keys) solo en Google Secret Manager — nunca en el repo ni en variables de entorno del build.

## Limitaciones conocidas y próximos pasos

- **Sesiones en memoria** — `InMemorySessionService` de ADK vive en RAM del contenedor; un reinicio pierde conversaciones activas. Con `min-instances=1` se evita el reinicio por inactividad; la solución de fondo (persistencia externa) queda pendiente.
- **Imagen del backend pesada (~2.1GB)** por dependencias no usadas de `google-adk[extensions]` — no afecta funcionamiento, sí tiempos de build.
- **CORS abierto (`*`)** en el backend — suficiente para este prototipo, se restringiría al dominio del frontend en un despliegue definitivo.
