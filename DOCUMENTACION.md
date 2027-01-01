# ⛪ ERP Parroquial - Confirmación ("Paz y Bien")

Sistema integral multi-año de gestión logística, académica, financiera, documental y de control de asistencia mediante códigos QR para programas de catequesis de Confirmación.

## 1. Arquitectura del Sistema

El sistema opera bajo una arquitectura cliente-servidor desacoplada y modular en la nube, conectando una API REST centralizada con un panel web administrativo, dos aplicaciones móviles Android (equipo de catequesis y portal del catequizando autenticado con PIN) y almacenamiento privado de archivos en Cloudflare R2.

```mermaid
graph TD
    subgraph Clientes
        WEB["🖥️ Panel Web Administrativo<br/>(Streamlit Cloud - dashboard.py, utils/, views/)"]
        APK_STAFF["📱 App Móvil Escáner QR<br/>(Flutter Android - erp_movil_catequesis)"]
        APK_PORTAL["🪪 App Portal del Catequizando<br/>(Flutter Android - portal_catequizandos)"]
    end

    subgraph Backend ["⚙️ Backend Centralizado (Render)"]
        API["FastAPI REST API<br/>(main.py, routers/, models.py, schemas.py, security.py, utils_r2.py)"]
    end

    subgraph Persistencia ["🗄️ Datos y Archivos en la Nube"]
        DB[("TiDB Cloud<br/>(MySQL Compatible)")]
        R2[("Cloudflare R2<br/>(Bucket privado S3)")]
    end

    WEB -->|HTTPS / JSON + JWT + Caché 45s| API
    APK_STAFF -->|HTTPS / JSON + JWT + Cola Offline| API
    APK_PORTAL -->|HTTPS / JSON + JWT + PIN + Foto R2| API
    API -->|SQLAlchemy ORM| DB
    API -->|boto3 / Stream privado autenticado| R2
```

### Estructura Modular del Repositorio (`erp-backend-fastapi`)

```text
erp-backend-fastapi/
├── .streamlit/
│   └── config.toml              # Tema franciscano y límite maxUploadSize = 5 MB
├── main.py                      # Punto de entrada FastAPI, errores (ERR-*), sync de esquema y limpieza inicial RL
├── database.py                  # Conexión SQLAlchemy a TiDB Cloud (Linux CA / certifi en Windows / MySQL local)
├── models.py                    # Modelos ORM (13 tablas, 110 columnas, índices por promoción y UNIQUE)
├── schemas.py                   # Esquemas de validación Pydantic v2
├── security.py                  # JWT (HS256, iat/exp), hashing bcrypt directo y validación de SECRET_KEY
├── utils_r2.py                  # Integración privada Cloudflare R2, compresión Pillow, recorte perfil y cuota (8 GB)
├── base_de_datos.sql            # Respaldo SQL sincronizado con models.py (13 tablas, 110 columnas) y seeders
├── routers/                     # Endpoints modularizados del Backend
│   ├── rt_deps.py               # RBAC (6 roles), revalidación TMP-* en vivo, Hora Perú y mensajes claros
│   ├── rt_auth.py               # Login Web/JWT, rate limit, claves TMP-* y gestión completa de usuarios
│   ├── rt_catequizandos.py      # CRUD catequizandos, ficha por rol, reset PIN, fotos/cuota oficina e importación
│   ├── rt_portal.py             # Portal con PIN: estado, validar apoderado, activar, login, RL TiDB y foto (2/2)
│   ├── rt_asistencias.py        # Escáner QR/manual, lote offline, padrón offline, auditoría y códigos SRV-*
│   ├── rt_tesoreria.py          # Conceptos, pagos monto fijo (Opción A boleta) y comprobantes R2
│   ├── rt_secretaria.py         # Documentos requisito, expedientes (con observacion) y archivos digitales R2
│   └── rt_dashboard.py          # KPIs/alertas filtrados por rol, multi-año y backup/restauración JSON (9 tablas)
├── dashboard.py                 # Punto de entrada Streamlit (Login, Sidebar RBAC, selector de año y enrutador)
├── utils/                       # Utilidades compartidas del Panel Web
│   ├── api.py                   # requests.Session(), caché 45s, extraer_error_api(), permisos y catálogos
│   ├── adjuntos.py              # Barra de cuota R2, cámara/subida, visor privado y confirmación al eliminar
│   ├── estilos.py               # CSS franciscano, caché Base64, html.escape() y buscador sin tildes
│   └── reportes.py              # Excel (@ texto para DNI/boleta/teléfonos), PDF adaptable y carnets QR A4
├── views/                       # Vistas independientes del Panel Web
│   ├── vista_resumen.py
│   ├── vista_visualizador.py
│   ├── vista_directorio.py
│   ├── vista_asistencias.py
│   ├── vista_tesoreria.py
│   ├── vista_secretaria.py
│   ├── vista_grupos.py
│   └── vista_admin.py
└── assets/                      # Portada, Tau e iconografía franciscana
```

### Stack Tecnológico

| Capa | Tecnologías | Despliegue | Responsabilidad |
| :--- | :--- | :--- | :--- |
| **Backend (API)** | Python 3.11+, FastAPI, SQLAlchemy, Pydantic v2, `python-jose` (JWT), `bcrypt`, `boto3`, `Pillow` | Render (`erp-parroquia-api.onrender.com`) | Reglas de negocio, RBAC, portal con PIN y cuota de fotos, rate limit en TiDB, errores en español, Hora Perú (`UTC-5`) y custodia R2. |
| **Base de Datos** | TiDB Cloud (compatible con MySQL) | TiDB Cloud | Persistencia relacional multi-año con integridad referencial, índices únicos y tabla de rate limiting (`portal_rate_limits`). |
| **Almacenamiento Privado** | Cloudflare R2 (API compatible con S3) | Cloudflare R2 | Custodia privada de partidas, DNI, comprobantes digitales y fotos de perfil recortadas (`512×512 px`), servidos de forma autenticada. |
| **Panel Web** | Python, Streamlit (`@st.cache_data`, `@st.cache_resource`, `@st.fragment`), Pandas, Altair, `fpdf2`, OpenPyXL, QRCode | Streamlit Cloud (`dashboard.py`) | Administración integral, gráficos, reportes, carnets QR A4, moderación de PIN/fotos y respaldos. |
| **App Escáner QR (Staff)** | Flutter (Dart: `mobile_scanner`, `wakelock_plus`, `http`, `flutter_launcher_icons`) | Android (APK Release) | Escáner QR continuo, búsqueda manual, cola offline, alertas con privacidad por rol y turnos `SRV-*`. |
| **App Portal Catequizandos** | Flutter (Dart: `http`, `shared_preferences`, `qr_flutter`, `image_picker`, `gal`, `path_provider`, `share_plus`, `flutter_launcher_icons`) | Android (APK Release) | Portal autenticado con DNI + PIN aleatorio: carnet QR exportable (foto obligatoria, límite `2/2`), asistencias, documentos y pagos. |

### Identidad Visual ("Paz y Bien")
- **Café Espresso (`#2B1E17`):** Menú lateral, barras superiores y controles principales.
- **Crema Cálido (`#F5EFE6`):** Fondo general, contenedores de lectura y fondo adaptativo del ícono móvil.
- **Caramelo / Tierra (`#9C6644`):** Botones primarios, bordes de énfasis, alertas y gráficos interactivos.
- **Rojo Confirmación (`RGB 170, 24, 24`):** Franja institucional superior en carnets QR (individuales, bloque A4 y carnet digital).
- **Tipografía e Iconografía:** *Times New Roman / Georgia* en web con tarjetas redondeadas y emblema de la Tau franciscana (`assets/`).

## 2. Optimización, Seguridad y Resiliencia

- **Control Global de Errores en Español (`main.py` + `utils/api.py`):**
  - Traduce errores de validación Pydantic (`422`), códigos HTTP genéricos en inglés y restricciones MySQL/TiDB (`IntegrityError` 1062, 1451, 1452, 1048, 1406) a mensajes claros (incluyendo campos del portal como `pin`, `pin_actual`, `pin_nuevo`, `ultimos4_apoderado` y `activacion_token`).
  - Los fallos de conexión a BD (`503`) e inesperados (`500`) devuelven un código de soporte (`ERR-XXXXXXXX`) cuyo traceback queda registrado en Render Logs para diagnóstico rápido.
  - En el panel web, `extraer_error_api()` procesa respuestas JSON, HTML de Render, errores de red y timeouts sin mostrar volcados técnicos; además, los formularios usan `clear_on_submit=False` y mensajes `flash_*` para no perder datos escritos si ocurre un error.
- **Autenticación, Rate Limit y Cuenta Interna:**
  - `security.py` usa `bcrypt` directo (límite de 72 bytes), exige `SECRET_KEY` en producción e incluye `iat` y `exp` en el JWT.
  - `obtener_usuario_actual` (`rt_deps.py`) revalida en TiDB en cada petición que el usuario esté activo, coincida `id_usuario` y siga vigente la clave `TMP-*`.
  - **Tokens aislados en el Portal (`rt_portal.py`):**
    - Sesión del catequizando: JWT con `scope="portal_catequizando"`, `sub="PORTAL:{id_cateq}"` (sin colisión con DNI de staff) y huella `pin_v` derivada de `pin_hash` (cambiar o resetear el PIN invalida al instante cualquier sesión abierta).
    - Activación en dos pasos: JWT temporal con `scope="portal_activacion"`, vigencia de **10 minutos** (`600 s`) y huella `ap_v` de los celulares de apoderado (si Secretaría modifica ese número antes de confirmar el PIN, el token deja de servir).
  - **Rate Limiting:**
    - En memoria (`rt_auth.py` y `rt_asistencias.py`) para logins web/APK y códigos `TMP-*` / `SRV-*`.
    - **Persistente en TiDB (`portal_rate_limits`, `rt_portal.py`):** bloquea tras **5 fallos por IP + DNI** o **10 por DNI** durante **15 minutos** (`HTTP 429` con encabezado `Retry-After` y mensaje del tiempo restante), y limita `/estado/{dni}` a **25 consultas por IP/minuto**. Almacena solo un hash SHA-256 truncado de la IP (`pin_ip:{dni}:{hash}`, `pin_dni:{dni}`, `estado_ip:{hash}`), usa `with_for_update()` con reintento ante `IntegrityError`, limpia los contadores al acertar y ejecuta purga oportunista (~2% de llamadas) y al inicio (`main.py`) de filas vencidas con más de 24 h.
  - La cuenta interna `00000001` (`Sistema Escaner`) está bloqueada para login web/APK y cualquier token antiguo asociado a ese DNI es rechazado.
- **Caché Segura y Rendimiento Web:**
  - `api_get()` usa `@st.cache_data(ttl=45)` validando `raise_for_status()`; las escrituras ejecutan `st.cache_data.clear()` y el sidebar ofrece **🔄 Actualizar datos**.
  - `get_http_session()` (`@st.cache_resource`) reutiliza conexiones HTTPS; `_img_b64()` cachea recursos gráficos; `@st.fragment` aísla tablas filtrables de Directorio y Asistencias.
  - `dashboard.py` limpia caches y datos/imágenes R2 temporales en sesión (`r2_links_activos`, `ficha_id_actual`, `flash_*`) al cerrar sesión, protegiendo PCs compartidas.
- **CORS (`main.py`):** Actualmente configurado con `allow_origins=["*"]` por compatibilidad durante desarrollo; la APK nativa no requiere comodín y puede restringirse antes del cierre si no se usará un cliente web externo.
- **Arranque en Frío (Render Free):** Al iniciar una jornada operativa, basta con realizar una primera petición (`GET /api/v1/health` o abrir el login) para despertar el servidor.

## 3. Modelo de Datos (13 tablas, 110 columnas)

Al arrancar (`main.py`), SQLAlchemy ejecuta `create_all` y aplica sentencias `ALTER TABLE` controladas para compatibilidad retroactiva. Cuando se añade por primera vez `foto_cambios_app`, marca `1` en los catequizandos que ya tenían foto cargada (`foto_key IS NOT NULL`). El esquema SQL completo vive en `base_de_datos.sql`.

```mermaid
erDiagram
    ROLES ||--o{ USUARIOS : "asigna"
    USUARIOS ||--o{ ASISTENCIAS : "registra"
    USUARIOS ||--o{ PAGOS : "cobra"
    USUARIOS ||--o{ EXPEDIENTES : "revisa"
    USUARIOS ||--o{ HISTORIAL_ESCANEOS : "audita"
    CATEQUIZANDOS ||--o{ ASISTENCIAS : "tiene"
    CATEQUIZANDOS ||--o{ PAGOS : "realiza"
    CATEQUIZANDOS ||--o{ EXPEDIENTES : "presenta"
    CONCEPTOS_PAGO ||--o{ PAGOS : "clasifica"
    DOCUMENTOS_REQUISITO ||--o{ EXPEDIENTES : "exige"

    ROLES {
        int id_rol PK
        string nombre_rol UK
        int nivel_acceso
    }
    USUARIOS {
        int id_usuario PK
        int id_rol FK
        string dni UK
        string nombres
        string password_hash
        bool estado
    }
    CONFIGURACION_SISTEMA {
        string clave PK
        string valor
    }
    CLAVES_TEMPORALES {
        int id_clave PK
        string codigo UK
        string modulos_permitidos
        bool solo_lectura
        datetime fecha_expiracion
        bool activa
        datetime creado_en
    }
    PORTAL_RATE_LIMITS {
        string clave PK
        int intentos
        datetime ventana_inicio
        datetime bloqueado_hasta
        datetime actualizado_en
    }
    CATEQUIZANDOS {
        int id_cateq PK
        string dni
        string nombres
        string apellidos
        string qr_token
        string colegio
        string grupo
        string salon
        string estado_bautismo
        string celular_joven
        string celular_apoderado_1
        string parentesco_apoderado_1
        string celular_apoderado_2
        string parentesco_apoderado_2
        int anio_ciclo
        string pin_hash
        string foto_key
        string foto_nombre
        string foto_mime
        int foto_tamano
        bool foto_bloqueada
        int foto_cambios_app
    }
    ASISTENCIAS {
        int id_asis PK
        int id_cateq FK
        int id_usuario FK
        datetime fecha_hora
        string tipo_asistencia
        string detalle_evento
        string estado
        string metodo_registro
        int anio_ciclo
    }
    CODIGOS_SERVICIO {
        int id_codigo PK
        string codigo UK
        string tipo_asistencia
        string detalle_evento
        string colegio_permitido
        string hora_limite_tardanza
        datetime creado_en
        datetime expira_en
        bool activo
        int anio_ciclo
    }
    HISTORIAL_ESCANEOS {
        int id_hist PK
        int id_usuario FK
        string codigo_servicio
        string identificador
        string nombre_alumno
        string colegio_alumno
        string tipo_asistencia
        string detalle_evento
        string resultado
        string motivo
        string metodo_registro
        bool fue_offline
        datetime fecha_hora
        int anio_ciclo
    }
    CONCEPTOS_PAGO {
        int id_concepto PK
        string nombre_conc
        decimal monto_base
        int anio_ciclo
    }
    PAGOS {
        bigint id_pago PK
        int id_cateq FK
        int id_usuario FK
        int id_concepto FK
        decimal monto
        string codigo_boleta
        string metodo_pago
        datetime fecha_hora
        int anio_ciclo
        string archivo_key
        string archivo_nombre
        string archivo_mime
        int archivo_tamano
    }
    DOCUMENTOS_REQUISITO {
        int id_doc PK
        string nombre_doc UK
        bool es_obligatorio
    }
    EXPEDIENTES {
        bigint id_exp PK
        int id_cateq FK
        int id_doc FK
        int id_usuario FK
        string estado
        string observacion
        datetime fecha_rec
        int anio_ciclo
        string archivo_key
        string archivo_nombre
        string archivo_mime
        int archivo_tamano
    }
```

### Índices Únicos Clave
- `catequizandos`: `uq_cateq_dni_anio (dni, anio_ciclo)` y `uq_cateq_qr_anio (qr_token, anio_ciclo)`.
- `conceptos_pago`: `uq_concepto_nombre_anio (nombre_conc, anio_ciclo)`.
- `pagos`: `uq_pago_concepto_promocion (id_cateq, id_concepto, anio_ciclo)`.
- `asistencias`: `uq_asistencia_evento (id_cateq, anio_ciclo, tipo_asistencia, detalle_evento)`. *(En una BD heredada se aplica tras limpiar duplicados).*
- `portal_rate_limits`: clave primaria `clave` e índice `ix_portal_rate_limits_actualizado_en` para purga de expirados.

## 4. Reglas de Negocio y Catálogos

- **Operación Multi-año:** Toda tabla operativa se segmenta por `anio_ciclo`. El `anio_activo` reside en `configuracion_sistema`. Consultar un año anterior en el panel web activa modo solo lectura; cambiar `anio_activo` es exclusivo del Administrador y exige escribir `CAMBIAR-{AÑO}`.
- **Colegios:** `Mercedes`, `Politécnico`, `Santa Mónica`, `César Vallejo`, `San Francisco de Borja` y `Particulares`.
- **Bautismo:** `Bautizado` | `Por bautizar`.
- **Grupos y Salones:**
  - *Grupos:* `Sin asignar`, `Grupo Único`, `Grupo A`, `Grupo B`, `Grupo C`, `Grupo D`.
  - *Salones:* `Sin asignar`, `Salón 1`, `Salón 2`, `Salón 3`, `Salón 4`.
- **Calendario Anual de Asistencias:**
  - *Catequesis:* 26 sesiones (`Tema 1` a `Tema 26`).
  - *Misas:* 30 sesiones (`Misa 1` a `Misa 30`).
  - *Actividades Parroquiales (9):* `Bienvenida`, `Corpus Christi`, `Pollada`, `Marcha por la Paz`, `San Francisco de Asis`, `Retiro Espiritual`, `Confesión`, `Ensayo de Ceremonia`, `Ceremonia`.
- **Asistencias Anti-duplicado:**
  - `tipo_asistencia` (`Catequesis`, `Misa` o `Actividad Parroquial`) y `detalle_evento` son obligatorios tanto al registrar como al generar códigos `SRV-*`.
  - Cada evento/tema se registra una sola vez por catequizando dentro de **toda la promoción (`anio_ciclo`)**, sin importar la fecha ni mayúsculas/minúsculas (`409 Conflict` ante duplicado o `IntegrityError`).
  - En registros online (`/api/v1/asistencia`) manda el reloj del servidor; en lotes offline (`/api/v1/asistencias/lote`, máx. **500** registros) se rechazan filas cuya fecha esté adelantada más de 10 minutos respecto al servidor.
  - Privacidad de alertas en APK: quienes tienen lectura en Tesorería ven `Debe {concepto} (S/ XX.XX)`; el resto solo ve `Pago pendiente: {concepto}`.
- **Portal del Catequizando (PIN, Validación y Regla de Fotos `2/2`):**
  - Activación en dos pasos: primero se validan los **últimos 4 dígitos** de `celular_apoderado_1` o `celular_apoderado_2` (`POST /api/v1/portal/validar-apoderado`, emite `activacion_token` por 10 min) y recién después se crea y confirma el PIN de 4 dígitos con teclado numérico aleatorio (`bcrypt`). *(Existe compatibilidad temporal con `ultimos4_apoderado` directo en `/activar` para APKs anteriores, pendiente de retirar tras migrar a todos los dispositivos).*
  - **Foto obligatoria para exportar carnet:** sin foto cargada en la app, los botones **Descargar** y **Compartir** quedan deshabilitados tanto en **Mi Carnet** como en **Ampliar**.
  - **Límite de subidas desde la APK (`MAX_SUBIDAS_FOTO_APP = 2`):** subida **#1** = foto inicial, subida **#2** = único cambio permitido. El backend valida y suma de forma atómica (`UPDATE ... WHERE foto_bloqueada = 0 AND foto_cambios_app < 2`) y rechaza un tercer intento (`403`).
  - **Sin eliminación desde la APK:** `DELETE /api/v1/portal/mi-foto` responde `403`. Solo la oficina puede eliminar o reemplazar fotos.
  - **Control de oficina (`Directorio`):** las subidas hechas por el equipo no consumen el cupo del joven; eliminar una foto no reinicia el contador automáticamente. El staff puede bloquear/desbloquear, autorizar **1 cambio más**, reiniciar contador a **`0/2`** y resetear el PIN (invalidando sesiones activas).
- **Tesorería (Monto Completo y Opción A de Boleta):**
  - No hay pagos por cuotas: se registra siempre el `monto_base` completo con `Decimal` y se bloquea un segundo cobro del mismo concepto al mismo catequizando en la promoción (`409 Conflict`).
  - `codigo_boleta` es obligatorio en backend y se guarda en mayúsculas (**Opción A**): **no permite** reutilizar la misma boleta en dos catequizandos distintos (`409 Conflict`), pero **sí permite** repetirla en el mismo catequizando para pagar varios conceptos en una sola visita.
  - Métodos válidos: `Efectivo`, `Yape` y `Transferencia`.
  - Al subir o reemplazar comprobantes digitales se conserva `pago.id_usuario` original para auditoría de quién cobró el dinero.
- **Secretaría y Archivos Privados (Cloudflare R2):**
  - Al marcar un documento como `Observado`, se registra el motivo (`observacion`), visible también en la pestaña **Documentos** y en la alerta superior del portal del catequizando.
  - Al adjuntar archivos a un documento ya marcado como `Entregado`, se conserva la fecha original de recepción (`fecha_rec`).
  - Formatos permitidos validados por *magic bytes*: `PDF`, `JPG`, `PNG`, `WEBP` (máx. **5 MB**, también fijado en `.streamlit/config.toml`).
  - Las imágenes de expedientes/pagos se optimizan con Pillow (máx. 2000 px por lado, JPEG calidad 85, tope de seguridad de 25 MP contra *decompression bombs*) y las **fotos de perfil** se recortan cuadradas a **`512×512 px`** (`procesar_foto_perfil`).
  - Cuota total de seguridad: **8.0 GB** por defecto (aviso en **7.0 GB**), visor privado en el panel web sin exponer enlaces públicos de R2 y borrado limpio en R2 al eliminar registros o catequizandos.
- **Zona Horaria (`UTC-5`):** La BD almacena marcas en UTC; la API (`_a_hora_peru`) y el Dashboard (`ahora_peru`) convierten fechas, reportes, backups, tardanzas, vencimientos y filtros a **Hora Perú (UTC-5)**.
- **Formato de Token QR:** `CAT-{DNI}` (se actualiza si se corrige el DNI).

## 5. Flujos de Seguridad

### 5.1 Control de Asistencia QR (`erp_movil_catequesis`)

```mermaid
sequenceDiagram
    actor Admin as Admin / Coordinador (Web)
    actor Cat as Catequista / Vocal / Admin (APK Staff)
    participant API as FastAPI (Render)
    participant DB as TiDB Cloud

    Admin->>API: POST /api/v1/admin/codigos-servicio<br/>(Catequesis, Tema 3, Mercedes, máx 4h, tardanza 15:15)
    API->>DB: Guarda código SRV-XXXXXXXX (anio_activo)
    API-->>Admin: Retorna código activo

    Cat->>API: POST /api/v1/movil/login (DNI, Pass, SRV-XXXXXXXX o vacío si es Admin/Coord)
    API->>DB: Valida rate limit, bloquea 00000001, valida bcrypt y vigencia
    API-->>Cat: Inicia turno bloqueado (o ADMIN-LIBRE con selectores)

    Cat->>API: POST /api/v1/asistencia (QR/DNI + SRV-XXXXXXXX)
    API->>DB: 1. Verifica código activo/vigente (401 si no)<br/>2. Exige tipo y detalle_evento (400)<br/>3. Verifica colegio permitido (403)<br/>4. Anti-duplicado en toda la promoción (409)<br/>5. Evalúa Presente/Tardanza con reloj servidor (UTC-5)<br/>6. Registra en historial_escaneos y oculta montos si no tiene Tesorería
    API-->>Cat: 200 OK + estado + alertas acordes al rol
```

### 5.2 Activación de PIN y Subida de Foto (`portal_catequizandos`)

```mermaid
sequenceDiagram
    actor Joven as Catequizando (APK Portal)
    participant API as FastAPI (rt_portal.py)
    participant DB as TiDB Cloud
    participant R2 as Cloudflare R2

    Joven->>API: GET /api/v1/portal/estado/{dni}
    API->>DB: Verifica RL estado_ip (25/min) y estado PIN/apoderado
    API-->>Joven: existe, primer_nombre, tiene_pin, tiene_apoderado

    Joven->>API: POST /api/v1/portal/validar-apoderado (DNI + últimos 4)
    API->>DB: Verifica RL persistente (5 IP+DNI / 10 DNI en 15 min)
    API-->>Joven: activacion_token JWT (10 min, huella ap_v)

    Joven->>API: POST /api/v1/portal/activar (DNI + activacion_token + PIN)
    API->>DB: Guarda pin_hash (bcrypt), limpia RL y emite JWT (PORTAL:*)
    API-->>Joven: access_token + ficha filtrada

    Joven->>API: POST /api/v1/portal/mi-foto (JPG/PNG/WEBP)
    API->>R2: Recorta 512x512 px y sube objeto privado
    API->>DB: UPDATE atómico (foto_bloqueada=0 y foto_cambios_app < 2)
    API-->>Joven: 200 OK + foto_cambios_app / foto_cambios_restantes (403 si >= 2)
```

## 6. Seguridad y Control de Acceso (RBAC)

### Matriz de Permisos Oficial (`routers/rt_deps.py`)

*Convención:* **L** = leer, **E** = escribir/editar, **B** = eliminar, **—** = sin acceso (desbloqueable con `TMP-*` únicamente en los 7 módulos operativos).

| Rol (Nivel) | Resumen | Visualizador | Directorio | Asistencias | Tesorería | Secretaría | Grupos | Accesos | Usuarios | Respaldos |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Administrador (1)** | L | L | L/E/B | L/E/B | L/E/B | L/E/B | L/E | L/E | L/E/B | L/E |
| **Coordinador (2)** | L | L | L/E | L/E | L | L | L/E | L/E | L/E* | — |
| **Secretario (3)** | L | L | L/E | L | — | L/E | — | — | — | — |
| **Tesorero (3)** | L | L | — | — | L/E | — | — | — | — | — |
| **Catequista (4)** | L | L | L | L | — | — | L | — | — | — |
| **Vocal (5)** | — | — | — | L | — | — | — | — | — | — |

> *`*` Coordinador solo gestiona usuarios operativos de nivel 3 a 5 (no Administrador/Coordinador ni borrado). Las claves temporales **`TMP-*`** solo habilitan `resumen`, `visualizador`, `directorio`, `asistencias`, `tesoreria`, `secretaria` y `grupos` en modo solo lectura o lectura/registro; no conceden permiso de **eliminar** ni acceso a `usuarios`, `accesos` o `respaldos`.*

### Privacidad en Servidor y Portal Autenticado
- `GET /api/v1/dashboard/resumen`, `GET /api/v1/dashboard/alertas` y `GET /api/v1/catequizandos/{id_cateq}/ficha-completa` **filtran en el backend** los datos de Tesorería y Secretaría si el rol actual no tiene permiso de lectura en esos módulos.
- El **Portal del Catequizando** (`routers/rt_portal.py` + app Flutter `portal_catequizandos`) exige **DNI + PIN personal de 4 dígitos (`bcrypt`)** con teclado numérico aleatorio, validación previa de identidad con los últimos 4 dígitos de Apoderado 1 o 2 (`activacion_token` de 10 min) y JWT propio (`scope="portal_catequizando"`). No expone listados globales y **omite teléfonos** (`Celular Joven`, `Apoderado 1`, `Apoderado 2`), **claves/metadatos de archivos R2**, **`id_exp`** y **nombres de voluntarios (`registrado_por`)**.

## 7. Módulos del Panel Web (`dashboard.py` + `views/`)

1. **📊 Resumen General (`vista_resumen.py`):** Encabezado con fecha en Hora Perú, KPIs filtrables (*General*, *Hoy*, *Por fecha*), gráficos de dona Altair y alertas filtrables por Colegio, Grupo y buscador; oculta métricas, gráficos y pestañas de Tesorería/Secretaría según permisos.
2. **🔎 Visualizador General (`vista_visualizador.py`):** Buscador sin tildes/multipalabra (`selector_con_buscador`) con **foto de perfil** y estado de cupo (`subidas usadas: X / 2`), KPIs, 5 pestañas detalladas (*Temas 1–26*, *Misas 1–30*, *Actividades*, *Pagos* y *Documentos*) y visor privado de comprobantes/archivos R2 en solo lectura.
3. **👥 Directorio de Catequizandos (`vista_directorio.py`):**
   - Registro/edición (`clear_on_submit=False`), tabla aislada con `@st.fragment`, exportación Excel/PDF y carnets QR en PDF/PNG (individual `85 × 54 mm` y bloque A4 de 10 por página con ajuste dinámico).
   - Sección **🔐 Portal del Catequizando (PIN y Foto de Perfil):** métricas (`PIN del Portal`, `Foto de Perfil`, `Subida desde App` y `Subidas App X / 2`), vista previa privada (`👁️ Ver foto de perfil` / `🙈 Ocultar foto`), reseteo de PIN, **🚫 Bloquear / 🔓 Habilitar subida de foto**, **✅ Autorizar 1 cambio más**, **🔄 Reiniciar contador (`0/2`)**, subida o **📷 cámara en vivo** (sin descontar cupo) y eliminación de foto (sin reiniciar contador).
4. **📋 Control de Asistencias (`vista_asistencias.py`):** Pestañas aisladas con `@st.fragment` para Catequesis, Misas y Actividades, más pestaña **Auditoría de Escaneos** (solo `Administrador` y `Coordinador`).
5. **💰 Tesorería (`vista_tesoreria.py`):** Catálogo anual, barra de cuota R2, buscador `selector_con_buscador` por catequizando, registro de pago con monto fijo, boleta física obligatoria, subida o **📷 cámara en vivo** de comprobante, filtros combinables, visor privado R2 y anulación con confirmación.
6. **📁 Secretaría (`vista_secretaria.py`):** Catálogo anual de documentos requisito, barra de cuota R2, buscador `selector_con_buscador`, campo de motivo de observación (`Observado`), subida o **📷 cámara en vivo** y visor privado R2 con confirmación al eliminar.
7. **🏫 Grupos y Salones (`vista_grupos.py`):** Asignación masiva por rangos A–Z (valida rangos invertidos y cruces entre bloques) y ajuste manual en tabla (`st.data_editor`) enviando solo las filas modificadas.
8. **🔐 Accesos Temporales (`vista_admin.py`):** Generación y revocación en vivo de códigos `SRV-*` (máx. 4h) y claves `TMP-*` acotadas por módulo y modo.
9. **👤 Gestión de Usuarios (`vista_admin.py`):** Creación (`clear_on_submit=False` con reseteo por versión), activación/baja, cambio de rol, reseteo de contraseña y eliminación segura (excluyendo `00000001`).
10. **💾 Respaldo y Restauración (`vista_admin.py` — *Solo Administrador*):**
    - Backup técnico `.json` de **9 tablas** (`configuracion_sistema`, `roles`, `usuarios`, `catequizandos` con `pin_hash` y campos `foto_*`/`foto_cambios_app`, `conceptos_pago`, `documentos_requisito`, `asistencias`, `pagos`, `expedientes` con `observacion`). No incluye `claves_temporales`, `codigos_servicio`, `historial_escaneos`, `portal_rate_limits` ni binarios de R2. Guardar el `.json` en privado porque contiene `password_hash` y `pin_hash`.
    - Respaldo legible `.xlsx` con las mismas 9 hojas (omite `password_hash` y `pin_hash`, y conserva DNI/teléfonos como texto).
    - Restauración `.json` sin sobrescribir existentes e importación masiva de catequizandos desde `.xlsx` (`dtype=str`).

## 8. Aplicaciones Móviles Android (Flutter)

### 8.1 App de Control y Escáner QR (`erp_movil_catequesis`)
- **Login con Turno / Modo Admin:** Catequistas y vocales ingresan con código `SRV-*` (bloqueado a evento, colegio y promoción); Administradores y Coordinadores pueden operar en modo `ADMIN-LIBRE`.
- **Escáner QR, Búsqueda Manual y Modo Offline:** Lectura continua de `CAT-{dni}`, búsqueda manual, descarga de padrón offline (`/api/v1/movil/padron-offline`) con alertas enmascaradas según rol y sincronización en lote (`/api/v1/asistencias/lote`, máx. 500 ítems) preservando la hora local dentro de márgenes válidos.
- **Validaciones en Vivo:** Bloqueo por colegio (`403`), anti-duplicado estricto en toda la promoción (`409`) y cálculo automático de `Presente` / `Tardanza` en Hora Perú.

### 8.2 App Portal del Catequizando (`portal_catequizandos`)
- **Activación y Acceso Seguro:** Flujo en pasos con DNI (recordado en `shared_preferences`), validación previa de los **últimos 4 dígitos del celular del apoderado** antes de crear el PIN (`activacion_token` de 10 min) y teclado numérico aleatorio para crear, confirmar, iniciar sesión y cambiar el PIN. Si Secretaría resetea el PIN, la sesión se invalida y vuelve a pedir activación.
- **Menú y Acciones:** El menú **`⋮`** permite **Subir/Cambiar foto** (o muestra `Foto bloqueada` / `Foto (autorizar en oficina)`), **Cambiar mi PIN**, **Bloquear app** y **Cambiar de DNI**.
- **Carnet QR Digital y Foto Obligatoria (`2/2`):**
  - Renderiza el carnet con `qr_flutter` y foto de perfil privada descargada desde la API.
  - **Sin foto cargada**, **Descargar** (`gal`) y **Compartir** (`share_plus`) permanecen deshabilitados tanto en **Mi Carnet** como en **Ampliar**, mostrando un aviso superior.
  - Muestra el contador de subidas (`1` inicial + `1` cambio permitido), avisa antes de usar el único cambio y pasa el botón a **`Ir a oficina`** al llegar a `2/2`. No incluye opción para borrar la foto.
- **Pestañas:** *Mi Carnet* (con progreso y alertas de documentos observados), *Asistencia* (filtros por categoría), *Documentos* (muestra el motivo cuando hay observación) y *Pagos* (resumen e historial).

## 9. Referencia de Endpoints (API REST)

| Router | Método | Ruta | Descripción |
| :--- | :---: | :--- | :--- |
| **`rt_asistencias.py`** | `GET` | `/api/v1/health` | Estado y hora UTC de la API. |
| | `POST` | `/api/v1/asistencia` | Registro online QR/manual (reloj servidor, anti-duplicado por promoción, alertas por rol). |
| | `POST` | `/api/v1/asistencias/lote` | Sincronización de cola offline (máx. 500 ítems por envío). |
| | `GET` | `/api/v1/asistencias` | Listado en Hora Perú filtrable por `tipo`, `fecha` y `anio`. |
| | `DELETE` | `/api/v1/asistencias/{id_asis}` | Eliminar asistencia del año operativo. |
| | `GET` | `/api/v1/admin/historial-escaneos` | Auditoría completa de escaneos (Admin/Coordinador). |
| | `GET / POST` | `/api/v1/admin/codigos-servicio` | Listar y crear códigos `SRV-*` (máx. 4h). |
| | `PUT` | `/api/v1/admin/codigos-servicio/{id_codigo}/revocar` | Revocar código `SRV-*` en vivo. |
| | `POST` | `/api/v1/movil/login` | Login de la APK de staff (bloquea `00000001` y aplica rate limit). |
| | `GET` | `/api/v1/movil/catequizandos/buscar` | Búsqueda rápida para registro manual en APK. |
| | `GET` | `/api/v1/movil/padron-offline` | Padrón ligero offline con alertas filtradas por rol. |
| **`rt_auth.py`** | `POST` | `/api/v1/admin/login` | Login Web con JWT y permisos efectivos. |
| | `POST` | `/api/v1/admin/validar-clave-temporal` | Validar y activar clave `TMP-*` en la sesión. |
| | `GET / POST` | `/api/v1/admin/claves-temporales` | Listar y crear claves `TMP-*` acotadas. |
| | `PUT` | `/api/v1/admin/claves-temporales/{id}/revocar` | Revocar clave `TMP-*` en vivo. |
| | `GET / POST` | `/api/v1/admin/usuarios` | Listar y crear usuarios. |
| | `PUT` | `/api/v1/admin/usuarios/{id}/estado` | Activar o desactivar cuenta. |
| | `PUT` | `/api/v1/admin/usuarios/{id}/rol` | Cambiar rol asignado. |
| | `PUT` | `/api/v1/admin/usuarios/{id}/password` | Resetear contraseña. |
| | `DELETE` | `/api/v1/admin/usuarios/{id}` | Eliminar cuenta sin historial operativo. |
| **`rt_portal.py`** | `GET` | `/api/v1/portal/estado/{dni}` | Consulta inicial (RL 25/min por IP): `primer_nombre`, `tiene_pin`, `tiene_apoderado`. |
| | `POST` | `/api/v1/portal/validar-apoderado` | Valida últimos 4 dígitos del apoderado (RL TiDB) y emite `activacion_token` (10 min). |
| | `POST` | `/api/v1/portal/activar` | Crea PIN (`bcrypt`) validando `activacion_token` (con fallback temporal legacy). |
| | `POST` | `/api/v1/portal/login` | Login del catequizando por DNI + PIN con RL persistente en TiDB (`429` + `Retry-After`). |
| | `GET` | `/api/v1/portal/mi-ficha` | Ficha propia filtrada (sin teléfonos, R2, `id_exp` ni `registrado_por`) + cupo `foto_*`. |
| | `PUT` | `/api/v1/portal/cambiar-pin` | Cambia el PIN validando el actual y renueva el JWT (`pin_v`). |
| | `POST` | `/api/v1/portal/mi-foto` | Sube foto recortada `512×512 px` a R2 con control atómico (`MAX_SUBIDAS_FOTO_APP = 2`). |
| | `GET` | `/api/v1/portal/mi-foto` | Devuelve la foto de perfil autenticada (`Cache-Control: private, no-store`). |
| | `DELETE` | `/api/v1/portal/mi-foto` | Bloqueado con `403` (solo oficina puede eliminar fotos). |
| **`rt_catequizandos.py`** | `GET / POST` | `/api/v1/catequizandos` | Listar directorio (incluye `*_raw` de PIN y cuota de foto) y registrar catequizando. |
| | `PUT / DELETE` | `/api/v1/catequizandos/{id_cateq}` | Actualizar o eliminar (limpia expedientes y foto de perfil en R2). |
| | `GET` | `/api/v1/catequizandos/{id_cateq}/ficha-completa` | Ficha integral filtrada según permisos de Tesorería y Secretaría. |
| | `POST` | `/api/v1/catequizandos/{id_cateq}/resetear-pin` | Borra `pin_hash` e invalida sesiones activas del portal. |
| | `GET / POST / DELETE` | `/api/v1/catequizandos/{id_cateq}/foto` | Ver, subir/reemplazar (no consume cupo del joven) o eliminar foto (no reinicia cupo). |
| | `PUT` | `/api/v1/catequizandos/{id_cateq}/foto-bloqueo` | Bloquea o habilita la subida de foto desde la app del catequizando. |
| | `POST` | `/api/v1/catequizandos/{id_cateq}/foto-autorizar` | Autoriza `+1` cambio de foto desde la app o reinicia el contador a `0/2`. |
| | `PUT` | `/api/v1/admin/catequizandos/asignar-masivo` | Asignación masiva de grupos y salones. |
| | `POST` | `/api/v1/admin/importar/catequizandos` | Importación masiva desde Excel (Solo Administrador). |
| **`rt_tesoreria.py`** | `GET` | `/api/v1/tesoreria/r2/estado` | Estado y cuota de almacenamiento Cloudflare R2. |
| | `GET` | `/tesoreria/balance` | Verificación de acceso a Tesorería. |
| | `GET / POST` | `/api/v1/tesoreria/conceptos` | Listar y crear conceptos de pago anuales. |
| | `GET / POST` | `/api/v1/tesoreria/pagos` | Listar pagos y registrar cobro completo con boleta Opción A. |
| | `DELETE` | `/api/v1/tesoreria/pagos/{id_pago}` | Anular pago y limpiar comprobante en R2. |
| | `POST / DELETE` | `/api/v1/tesoreria/pagos/{id_pago}/archivo` | Subir/reemplazar o eliminar comprobante en R2 (conserva `id_usuario`). |
| | `GET` | `/api/v1/tesoreria/pagos/{id_pago}/archivo-url` | Enlace firmado temporal de lectura/descarga. |
| **`rt_secretaria.py`** | `GET` | `/api/v1/secretaria/r2/estado` | Estado y cuota de almacenamiento Cloudflare R2. |
| | `GET / POST` | `/api/v1/secretaria/documentos` | Listar y crear documentos requisito. |
| | `DELETE` | `/api/v1/secretaria/documentos/{id_doc}` | Eliminar documento del catálogo. |
| | `POST` | `/api/v1/secretaria/expedientes` | Registrar o actualizar estado y `observacion` (conserva fecha si ya estaba `Entregado`). |
| | `GET` | `/api/v1/secretaria/expedientes/{dni}` | Consultar expediente completo de un catequizando. |
| | `DELETE` | `/api/v1/secretaria/expedientes/{id_exp}` | Eliminar registro y limpiar archivo R2. |
| | `POST / DELETE` | `/api/v1/secretaria/expedientes/{id_exp}/archivo` | Subir/reemplazar o eliminar archivo digital en R2. |
| | `GET` | `/api/v1/secretaria/expedientes/{id_exp}/archivo-url` | Enlace firmado temporal de lectura/descarga. |
| **`rt_dashboard.py`** | `GET` | `/api/v1/dashboard/resumen` | KPIs generales filtrados por permisos de Tesorería/Secretaría. |
| | `GET` | `/api/v1/dashboard/alertas` | Alertas de asistencia, y de pagos/docs solo si el rol tiene lectura. |
| | `GET` | `/api/v1/admin/backup/exportar` | Exportar respaldo JSON completo de 9 tablas (Solo Administrador). |
| | `POST` | `/api/v1/admin/backup/restaurar` | Restaurar respaldo JSON respetando dependencias (Solo Administrador). |
| | `GET` | `/api/v1/admin/ciclos` | Listar promociones disponibles y `anio_activo`. |
| | `PUT` | `/api/v1/admin/anio-activo` | Cambiar promoción operativa con confirmación `CAMBIAR-{AÑO}`. |

## 10. Despliegue, Variables de Entorno y Mantenimiento

### Variables de Entorno en Render (`erp-parroquia-api`)
- **Obligatorias:** `DATABASE_URL`, `SECRET_KEY`, `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET_NAME`.
- **Opcionales:** `ACCESS_TOKEN_EXPIRE_MINUTES` (default `480`), `R2_ENDPOINT_URL`, `R2_MAX_TOTAL_GB` (default `8.0`), `R2_WARN_TOTAL_GB` (default `7.0`), `R2_PRESIGNED_EXPIRES` (default `600`).

### Backend y Panel Web (GitHub → Render & Streamlit Cloud)
```powershell
git add -A
git commit -m "Descripción del cambio"
git push origin main
```

### Compilación de las APKs (Flutter)
```powershell
# App de Control y Escáner QR (erp_movil_catequesis)
flutter analyze
flutter build apk --release

# App Portal del Catequizando (portal_catequizandos)
flutter pub get
flutter analyze
flutter test
flutter build apk --release
```
El instalador generado se ubica en `build/app/outputs/flutter-apk/app-release.apk`. *(En `portal_catequizandos`, `share_plus` puede mostrar una advertencia de Kotlin Gradle Plugin / KGP en rojo en PowerShell; no impide compilar actualmente, aunque probablemente requerirá actualizar el plugin en futuras versiones de Flutter).*

### Desbloqueo Manual de Rate Limiting (TiDB Cloud)
```sql
-- Revisar bloqueos e intentos activos
SELECT clave, intentos, ventana_inicio, bloqueado_hasta, actualizado_en
FROM portal_rate_limits
ORDER BY actualizado_en DESC;

-- Desbloquear un DNI específico (por IP+DNI y global)
DELETE FROM portal_rate_limits
WHERE clave = 'pin_dni:TU_DNI'
   OR clave LIKE 'pin_ip:TU_DNI:%';
```

### Recomendaciones Operativas y Pendientes de Cierre
- Descargar un **Backup Técnico (`.json`)** semanal desde `💾 Respaldo y Restauración` y guardarlo en una carpeta privada (complementar periódicamente con respaldo de los archivos en Cloudflare R2; el `.json` no incluye binarios de R2 ni `portal_rate_limits`, pero sí `password_hash` y `pin_hash`).
- Ante cualquier mensaje con código `ERR-XXXXXXXX`, buscar ese código en **Render → `erp-parroquia-api` → Logs** para ubicar la causa exacta.
- Antes de una jornada masiva, abrir `/api/v1/health` o el login del Dashboard ~1 minuto antes para despertar Render y generar los códigos `SRV-*` indicando siempre tema/misa, colegio y hora límite de tardanza.
- Verificar en cada entrega que el **Código de Boleta Física** coincida con el talonario y pulsar **🔄 Actualizar datos** si se necesitan ver al instante registros recién escaneados en puerta.
- **Antes del pase definitivo a producción:** seguir el documento `plan_limpieza_produccion.md` para depurar datos/archivos de prueba (sin perder cuentas ni roles), confirmar `anio_activo` (`2026` vs. `2027`), revisar la política `CORS` en `main.py` y retirar el fallback temporal `ultimos4_apoderado` en `POST /api/v1/portal/activar` cuando todos los dispositivos tengan instalada la versión nueva de la APK.