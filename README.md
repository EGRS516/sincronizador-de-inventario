# Sincronizador de Inventario

Este proyecto es una solución empresarial robusta diseñada para la sincronización bidireccional y en tiempo real de inventarios y leads entre Shopify y los principales CRMs del mercado (HubSpot y Salesforce). Implementado con una arquitectura orientada a eventos y microservicios, garantiza la integridad de los datos mediante el manejo inteligente de límites de tasa (rate limiting), reintentos automáticos con retroceso exponencial y una capa de seguridad de grado industrial basada en firmas HMAC.

> Sincronizador listo para producción entre Shopify ↔ HubSpot / Salesforce.
> Construido con **FastAPI · MongoDB · Redis · ARQ · Docker**.

---

## ✨ Características Clave

| Característica | Implementación |
|---|---|
| **Control de Tasa (Rate Limiting)** | Algoritmo Token-bucket mediante scripts Lua atómicos en Redis. Respeta los límites de Shopify (40 llamadas), HubSpot (100 req/10s) y Salesforce. Los workers gestionan las esperas de forma transparente — sin errores 429. |
| **Transformación de Datos** | Motor de mapeo de campos basado en YAML. Cero nombres de campos "hardcoded" en Python. Soporta renombrado, conversión de tipos, campos calculados y resolución de rutas anidadas. |
| **11 Eventos de Shopify** | `customers/create·update`, `products/create·update·delete`, `orders/create·updated·cancelled·fulfilled`, `refunds/create`, `checkouts/update`. |
| **CRM Dual** | HubSpot (v3 API) y Salesforce (REST API) — seleccionable por webhook mediante el parámetro `?destination=` en la URL. |
| **Seguridad de Webhooks** | Verificación de firmas HMAC-SHA256 en tiempo constante para cada webhook entrante de Shopify. |
| **Workers Asíncronos** | ARQ (cola de Redis asíncrona) con lógica de reintentos y retroceso exponencial (hasta 5 intentos: 2→4→8→16 s). |
| **Seguimiento de Trabajos** | Cada tarea de sincronización se almacena en MongoDB con historial de estados completo (`pending → processing → done/failed/retrying`). |
| **Docker-first** | `docker compose up` — 5 servicios, healthchecks, políticas de reinicio e interfaz UI de Mongo-Express incluida. |

---

## Inicio Rápido

### Requisitos Previos
- Docker ≥ 26 y Docker Compose ≥ 2.24

### 1. Clonar y configurar

```bash
git clone <repo-url>
cd "sincronizador de inventario"
cp .env.example .env
# Edita el archivo .env con tus credenciales de Shopify, HubSpot y/o Salesforce
```

### 2. Lanzamiento

```bash
docker compose up -d
```

Servicios disponibles:
| URL | Servicio |
|---|---|
| http://localhost:8000/docs | FastAPI Swagger UI |
| http://localhost:8000/health | Verificación de salud (Health check) |
| http://localhost:8081 | Mongo-Express (Explorador de DB) |

### 3. Enviar un webhook de prueba

```bash
# Generar firma HMAC
SECRET="tu_secreto_de_webhook_shopify"
PAYLOAD='{"id":1,"email":"test@example.com","first_name":"Ana","last_name":"Garcia","total_spent":"150.00","tags":"vip"}'
SIG=$(echo -n "$PAYLOAD" | openssl dgst -sha256 -hmac "$SECRET" -binary | base64)

# Disparar el webhook
curl -X POST "http://localhost:8000/webhooks/shopify/customers-create?destination=hubspot" \
  -H "Content-Type: application/json" \
  -H "X-Shopify-Hmac-SHA256: $SIG" \
  -d "$PAYLOAD"
```

### 4. Monitorear trabajos

```bash
# Listar todos los trabajos
curl http://localhost:8000/sync/jobs | jq .

# Filtrar por estado
curl "http://localhost:8000/sync/jobs?status=done"

# Consultar cubetas de límites de tasa
curl http://localhost:8000/sync/rate-limits | jq .
```

---

## 📁 Estructura del Proyecto

```
.
├── app/
│   ├── api/routes/
│   │   ├── health.py       # GET  /health
│   │   ├── webhooks.py     # POST /webhooks/shopify/{event}
│   │   └── sync.py         # GET  /sync/jobs, /sync/rate-limits
│   ├── core/
│   │   ├── config.py       # pydantic-settings (variables de entorno)
│   │   ├── database.py     # Cliente asíncrono Motor para MongoDB
│   │   ├── redis.py        # Pool de conexiones asíncronas Redis
│   │   └── security.py     # Verificación HMAC-SHA256
│   ├── models/
│   │   ├── sync_job.py     # Modelo de documento MongoDB + helpers
│   │   └── shopify_payload.py  # Modelos Pydantic para los 11 eventos
│   ├── services/
│   │   ├── rate_limiter.py # Token-bucket (script Lua en Redis)
│   │   ├── transformer.py  # Motor de mapeo de campos YAML
│   │   └── worker.py       # Worker ARQ + lógica de reintentos
│   └── adapters/
│       ├── base.py         # Clase base CRMAdapter ABC
│       ├── hubspot.py      # Implementación HubSpot v3
│       └── salesforce.py   # Implementación Salesforce REST
├── mappings/
│   ├── shopify_to_hubspot.yaml
│   └── shopify_to_salesforce.yaml
├── tests/
│   ├── conftest.py         # Fixtures (Mocks de I/O)
│   ├── test_rate_limiter.py
│   ├── test_transformer.py
│   └── test_webhooks.py
├── Dockerfile
├── docker-compose.yml
└── .env.example
```

---

## 🔧 Variables de Entorno

Consulta [`.env.example`](.env.example) para la lista completa. Variables clave:

| Variable | Descripción |
|---|---|
| `SHOPIFY_WEBHOOK_SECRET` | Se encuentra en Shopify Admin → Configuración → Notificaciones |
| `HUBSPOT_ACCESS_TOKEN` | Token de App Privada de HubSpot |
| `SF_USERNAME` / `SF_PASSWORD` / `SF_SECURITY_TOKEN` | Credenciales de Salesforce |
| `SHOPIFY_BUCKET_CAPACITY` | Créditos máximos de API Shopify (defecto: 40) |
| `SHOPIFY_BUCKET_REFILL_RATE` | Créditos por segundo (defecto: 2.0) |
| `MAX_JOB_RETRIES` | Máximos reintentos por trabajo (defecto: 5) |

---

## 🧪 Ejecución de Pruebas

```bash
# Instalar dependencias de desarrollo
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install pytest pytest-asyncio pytest-mock anyio coverage "pydantic[email]"

# Ejecutar los 88 tests unitarios (no requiere servicios externos)
pytest tests/ -v

# Con reporte de cobertura
coverage run -m pytest tests/
coverage report -m
```

Todas las pruebas son **tests unitarios puros** — no requieren MongoDB, Redis ni conexión a internet.

---

## 🏗️ Arquitectura

```
Shopify (webhook) ──► FastAPI API ──► MongoDB (Almacena SyncJob)
                                   └──► Redis Queue (Encola en ARQ)
                                             │
                                     ARQ Worker (asíncrono)
                                             │
                               ┌─── Limitador de Tasa ───┐
                               │   (token-bucket / Redis)│
                               └─────────────────────────┘
                                             │
                               ┌─────────────────────────┐
                               │ Motor Transf. (YAML)    │
                               └─────────────────────────┘
                                             │
                               ┌─────────────────────────┐
                               │ Adaptador CRM           │
                               │ ├── HubSpotAdapter      │
                               │ └── SalesforceAdapter   │
                               └─────────────────────────┘
```

---

## 🗺️ Mapeo de Eventos Shopify → CRM

| Evento Shopify | Objeto HubSpot | Objeto Salesforce |
|---|---|---|
| `customers/create` | Contacto (crear) | Contact (crear) |
| `customers/update` | Contacto (actualizar por email) | Contact (upsert por ID) |
| `products/create` | Producto | Product2 |
| `products/update` | Producto (actualizar por SKU) | Product2 (upsert por ID) |
| `products/delete` | Producto (archivar) | Product2 (desactivar) |
| `orders/create` | Negocio (Etapa Prospecting) | Opportunity (Prospecting) |
| `orders/updated` | Negocio (actualizar monto) | Opportunity (actualizar) |
| `orders/cancelled` | Negocio → Cerrado Perdido | Opportunity → Cerrado Perdido |
| `orders/fulfilled` | Negocio → Cerrado Ganado | Opportunity → Cerrado Ganado |
| `refunds/create` | Negocio (ajuste de monto) | Opportunity (monto - reembolso) |
| `checkouts/update` | Contacto (carrito abandonado) | Lead (carrito abandonado) |

---

## 📌 Campos Personalizados de Salesforce Requeridos

Crea estos campos personalizados en tu organización de Salesforce:

| Objeto | Nombre de API del Campo | Tipo |
|---|---|---|
| Contact | `Shopify_Customer_ID__c` | Texto (ID Externo) |
| Contact | `Lifetime_Value__c` | Moneda |
| Product2 | `Shopify_Product_ID__c` | Texto (ID Externo) |
| Product2 | `Quantity_Available__c` | Número |
| Opportunity | `Shopify_Order_ID__c` | Texto (ID Externo) |
| Opportunity | `Email__c` | Correo electrónico |
| Lead | `Shopify_Checkout_ID__c` | Texto |
| Lead | `Abandoned_Checkout_URL__c` | URL |
