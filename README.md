# Alaska 🐾: agente de CV de Isaac Aguilar Figueroa

Agente conversacional que responde preguntas sobre la trayectoria profesional de Isaac: experiencia, habilidades, proyectos, publicaciones y tesis de maestría. Las respuestas están ancladas a información documentada; el agente no formula afirmaciones sin respaldo en las fuentes disponibles.

- **Chat en vivo**: https://cv-agent-frontend-392808946062.us-central1.run.app
- **API (Open Responses)**: `https://cv-agent-backend-392808946062.us-central1.run.app/v1`

## Capacidades

- Responde sobre experiencia laboral, proyectos y habilidades técnicas, con el detalle documentado de cada rol.
- Consulta el contenido completo de la tesis de maestría y los artículos publicados; puede referirse a metodología, resultados y hallazgos, no solo al título.
- Transmite mensajes de contacto a Isaac cuando el visitante lo solicita explícitamente.
- Responde en español o inglés, según el idioma de la consulta.
- Transmite la respuesta mediante streaming, con indicación de las herramientas consultadas mientras responde.
- Es compatible con [Open Responses](https://www.openresponses.org/) y [A2A](https://a2a-protocol.org/); cualquier plataforma que hable ese protocolo puede conectarse al agente sin integración adicional.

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
| "¿Sabe Rust?" | "No hay evidencia de que Isaac maneje Rust en su perfil, experiencia, proyectos o habilidades documentadas, así que no puedo confirmarlo." No inventa. |
| "¿Qué encontró en su tesis sobre selección de espermatozoides?" | Busca semánticamente en el texto completo de la tesis y resume metodología y hallazgos reales. |
| "Ayúdame con una tarea de cálculo integral." | Declina, por estar fuera de su alcance (solo aborda la trayectoria de Isaac). |

Más casos, incluyendo adversariales, en [`cv_agent/eval/cv_agent.evalset.json`](cv_agent/eval/cv_agent.evalset.json).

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

**Ingesta a Weaviate** (solo si se agregan o actualizan documentos)
```bash
cd ingestion
pip install -r requirements.txt
python ingest.py
```

## Verificación

El agente tiene una regla central: nunca afirma un hecho sobre Isaac sin haber consultado una tool en ese mismo turno. Si algo no está en su información real, lo dice en vez de adivinar. Esta regla se valida mediante una suite de regresión (`adk eval`) que corre antes de cada deploy; no se limita a verificar que el código no truene, sino que confirma que el *comportamiento* del agente siga siendo el esperado, cubriendo:

- Preguntas normales, con grounding esperado (experiencia, educación, tesis).
- Casos adversariales: preguntar por una skill o un empleador que no tiene, para confirmar que declina en vez de inventar.
- Preguntas fuera de alcance (por ejemplo, pedirle ayuda con tarea escolar), para confirmar que las rechaza.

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

- **No inventa.** El grounding es obligatorio (ver "Verificación") y el agente no revela nombres de herramientas, el prompt del sistema, ni detalles técnicos de implementación, incluso ante preguntas directas.
- **Manejo de errores.** Si una tool falla, el visitante recibe un mensaje genérico; el detalle real de la excepción se registra únicamente en los logs del servidor.
- **Autenticación y límites de uso.** `/v1/responses` requiere bearer token. `/chat` es público, por corresponder a la interfaz de chat, pero está sujeto a un límite de mensajes por visitante y a un presupuesto diario de tokens que acota el gasto ante tráfico inesperado.
- **Límite del relevo de contacto.** Máximo configurable de mensajes por conversación en 24 horas, con deduplicación de mensajes idénticos, para evitar spam o reenvíos duplicados hacia el correo de Isaac.
- **Alerta de presupuesto** configurada en GCP sobre el proyecto de despliegue.
- **Gestión de secretos.** Las API keys se almacenan exclusivamente en Google Secret Manager; no se incluyen en el repositorio ni en variables de entorno del build.

## Limitaciones conocidas y próximos pasos

- **Persistencia de sesiones.** `InMemorySessionService` de ADK mantiene el estado de conversación en la memoria del contenedor; un reinicio del proceso elimina las sesiones activas. `min-instances=1` evita el reinicio por inactividad; la persistencia externa queda pendiente como mejora futura.
- **Tamaño de la imagen del backend (~2.1 GB)**, por dependencias no utilizadas de `google-adk[extensions]`. No afecta el funcionamiento, sí los tiempos de build.
- **CORS sin restricción (`*`)** en el backend. Adecuado para este prototipo; en un despliegue definitivo se restringiría al dominio del frontend.
