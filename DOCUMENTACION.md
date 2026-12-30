# ⛪ ERP Parroquial - Confirmación ("Paz y Bien")

Sistema integral de gestión logística, académica, financiera, documental y de control de asistencia mediante códigos QR para programas de catequesis de Confirmación.

---

## 1. Arquitectura del Sistema

El sistema opera bajo una arquitectura cliente-servidor desacoplada y modular en la nube, conectando una API REST centralizada con un panel web administrativo y dos aplicaciones móviles Android (una operativa para el equipo de catequesis y otra de autogestión en solo lectura para los catequizandos).

```mermaid
graph TD
    subgraph Clientes
        WEB["🖥️ Panel Web Administrativo<br/>(Streamlit Cloud - dashboard.py, utils/, views/)"]
        APK_STAFF["📱 App Móvil Escáner QR<br/>(Flutter Android - erp_movil_catequesis)"]
        APK_PORTAL["🪪 App Portal del Catequizando<br/>(Flutter Android - portal_catequizandos)"]
    end

    subgraph Backend ["⚙️ Backend Centralizado (Render)"]
        API["FastAPI REST API<br/>(main.py, routers/, models.py, schemas.py, security.py)"]
    end

    subgraph Persistencia ["🗄️ Base de Datos en la Nube"]
        DB[("TiDB Cloud<br/>(MySQL Compatible)")]
    end

    WEB -->|HTTPS / JSON + Session + Caché 45s| API
    APK_STAFF -->|HTTPS / JSON + Cola Offline| API
    APK_PORTAL -->|HTTPS / JSON Consulta por DNI| API
    API -->|SQLAlchemy ORM| DB
```

### Estructura Modular del Repositorio (`erp-backend-fastapi`)

```text
erp-backend-fastapi/
├── main.py                      # Punto de entrada FastAPI, migraciones y registro de routers
├── database.py                  # Conexión SQLAlchemy a TiDB Cloud
├── models.py                    # Modelos ORM
├── schemas.py                   # Esquemas de validación Pydantic
├── security.py                  # JWT y hashing bcrypt
├── routers/                     # Endpoints modularizados del Backend
│   ├── rt_deps.py               # Dependencias compartidas, RBAC y conversión a Hora Perú
│   ├── rt_auth.py               # Login Web/JWT, claves temporales y usuarios
│   ├── rt_catequizandos.py      # CRUD catequizandos, ficha integral, consulta portal DNI e importación
│   ├── rt_asistencias.py        # Escáner QR/manual, asistencias, /health, códigos APK y login móvil
│   ├── rt_tesoreria.py          # Conceptos, pagos con boleta y balance
│   ├── rt_secretaria.py         # Documentos requisito y expedientes
│   └── rt_dashboard.py          # KPIs, alertas y respaldo/restauración JSON
├── dashboard.py                 # Punto de entrada Streamlit (Login, Sidebar RBAC y enrutador)
├── utils/                       # Utilidades compartidas del Panel Web
│   ├── api.py                   # requests.Session(), caché segura (45s), hora Perú y catálogos
│   ├── estilos.py               # CSS franciscano, caché de imágenes Base64 y buscador reutilizable
│   └── reportes.py              # Exportación Excel/PDF y carnets QR (franja roja)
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
| **Backend (API)** | Python 3.11+, FastAPI, SQLAlchemy, Pydantic, `python-jose` (JWT), `passlib` (bcrypt) | Render (`erp-parroquia-api.onrender.com`) | Reglas de negocio, autenticación, RBAC, validaciones en tiempo real, conversión a Hora Perú (`UTC-5`) y migración automática de esquema. |
| **Base de Datos** | TiDB Cloud (compatible con MySQL) | TiDB Cloud | Almacenamiento relacional persistente con integridad referencial. |
| **Panel Web** | Python, Streamlit (`@st.cache_data`, `@st.cache_resource`, `@st.fragment`), Pandas, Altair, FPDF, OpenPyXL, QRCode | Streamlit Cloud | Administración integral, gráficos interactivos, reportes Excel/PDF, carnets QR A4, tesorería, secretaría y backups. |
| **App Escáner QR (Staff)** | Flutter (Dart: `mobile_scanner`, `wakelock_plus`, `http`, `flutter_launcher_icons`) | Android (APK Release) | Escáner QR continuo, búsqueda manual, selectores de evento/colegio, cola offline y alertas en vivo para catequistas y administradores. |
| **App Portal Catequizandos** | Flutter (Dart: `http`, `shared_preferences`, `qr_flutter`, `flutter_launcher_icons`) | Android (APK Release) | Autogestión en solo lectura por DNI: carnet QR digital, historial de asistencias, estado de documentos y balance de pagos. |

### Identidad Visual ("Paz y Bien")
El Panel Web y ambas aplicaciones móviles comparten una estética franciscana unificada:
- **Café Espresso (`#2B1E17`):** Menú lateral, barras superiores y controles principales.
- **Crema Cálido (`#F5EFE6`):** Fondo general, contenedores de lectura y fondo adaptativo del ícono móvil.
- **Caramelo / Tierra (`#9C6644`):** Botones primarios, bordes de énfasis, alertas y gráficos interactivos.
- **Rojo Confirmación (`RGB 170, 24, 24`):** Franja institucional superior en los carnets QR (individuales y en bloque A4).
- **Tipografía e Iconografía:** *Times New Roman / Georgia* en web con tarjetas redondeadas y emblema de la Tau franciscana (`assets/`).

---

## 2. Optimización de Rendimiento y Resiliencia

- **Caché Segura en Consultas GET (`utils/api.py`):** Las vistas principales consultan la API mediante `api_get()` respaldada por `@st.cache_data(ttl=45)`. El wrapper valida con `raise_for_status()` antes de cachear, evitando almacenar respuestas vacías ante micro-cortes de red.
- **Invalidación Automática y Recarga Manual:** Toda operación de escritura (`POST`, `PUT`, `DELETE`, restauración e importación Excel) limpia la caché (`st.cache_data.clear()`) antes de refrescar. Además, el Sidebar incluye el botón **🔄 Actualizar datos** para forzar lecturas en vivo.
- **Reutilización de Conexiones HTTPS:** `get_http_session()` (`@st.cache_resource`) mantiene una instancia persistente de `requests.Session()`, reduciendo la latencia de negociación TLS frente a Render.
- **Caché de Recursos Estáticos:** `_img_b64()` utiliza `@st.cache_data` para codificar la portada, la Tau y los íconos una sola vez por sesión.
- **Renderizado Parcial (`@st.fragment`):** Las tablas filtrables de **Directorio de Catequizandos** y **Control de Asistencias** se ejecutan en fragmentos aislados para que escribir en buscadores o cambiar filtros no recargue toda la página.
- **Gestión de Arranque en Frío (Render Free):** El backend se activa bajo demanda sin depender de servicios externos de ping continuo. Al iniciar una jornada operativa, basta con realizar una primera solicitud de calentamiento (`GET /api/v1/health` o abrir el login) y los clientes contemplan tiempos de espera adecuados para absorber el despertar del servicio.

---

## 3. Modelo de Datos (Diagrama Entidad-Relación)

Al iniciar el servidor (`main.py`), SQLAlchemy sincroniza las tablas (`create_all`) y ejecuta sentencias `ALTER TABLE` controladas para mantener compatibilidad retroactiva sin pérdida de datos.

```mermaid
erDiagram
    ROLES ||--o{ USUARIOS : "asigna"
    USUARIOS ||--o{ ASISTENCIAS : "registra"
    USUARIOS ||--o{ PAGOS : "cobra"
    USUARIOS ||--o{ EXPEDIENTES : "revisa"
    CATEQUIZANDOS ||--o{ ASISTENCIAS : "tiene"
    CATEQUIZANDOS ||--o{ PAGOS : "realiza"
    CATEQUIZANDOS ||--o{ EXPEDIENTES : "presenta"
    CONCEPTOS_PAGO ||--o{ PAGOS : "clasifica"
    DOCUMENTOS_REQUISITO ||--o{ EXPEDIENTES : "exige"

    ROLES {
        int id_rol PK
        string nombre_rol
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
    CATEQUIZANDOS {
        int id_cateq PK
        string dni UK
        string nombres
        string apellidos
        string qr_token UK
        string colegio
        string grupo
        string salon
        string estado_bautismo
        string celular_joven
        string celular_apoderado_1
        string parentesco_apoderado_1
        string celular_apoderado_2
        string parentesco_apoderado_2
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
    }
    CONCEPTOS_PAGO {
        int id_concepto PK
        string nombre_conc UK
        decimal monto_base
    }
    PAGOS {
        int id_pago PK
        int id_cateq FK
        int id_usuario FK
        int id_concepto FK
        decimal monto
        string codigo_boleta
        string metodo_pago
        datetime fecha_hora
    }
    DOCUMENTOS_REQUISITO {
        int id_doc PK
        string nombre_doc UK
        bool es_obligatorio
    }
    EXPEDIENTES {
        int id_exp PK
        int id_cateq FK
        int id_doc FK
        int id_usuario FK
        string estado
        datetime fecha_rec
    }
    CLAVES_TEMPORALES {
        int id_clave PK
        string codigo UK
        datetime fecha_expiracion
        bool activa
    }
    CODIGOS_SERVICIO {
        int id_codigo PK
        string codigo UK
        string tipo_asistencia
        string detalle_evento
        string colegio_permitido
        string hora_limite_tardanza
        datetime expira_en
        bool activo
    }
```

---

## 4. Reglas de Negocio y Catálogos

- **Colegios:** `Mercedes`, `Politécnico`, `Santa Mónica`, `César Vallejo`, `San Francisco de Borja` y `Particulares` (colegios privados y externos a la zona).
- **Bautismo:** `Bautizado` | `Por bautizar`.
- **Grupos y Salones:**
  - *Grupos:* `Sin asignar`, `Grupo Único`, `Grupo A`, `Grupo B`, `Grupo C`, `Grupo D`.
  - *Salones:* `Sin asignar`, `Salón 1`, `Salón 2`, `Salón 3`, `Salón 4`.
- **Calendario Anual de Asistencias:**
  - *Catequesis:* 26 sesiones (`Tema 1` a `Tema 26`).
  - *Misas:* 30 sesiones (`Misa 1` a `Misa 30`).
  - *Actividades Parroquiales (9):* `Bienvenida`, `Corpus Christi`, `Pollada`, `Marcha por la Paz`, `San Francisco de Asis`, `Retiro Espiritual`, `Confesión`, `Ensayo de Ceremonia`, `Ceremonia`.
- **Tesorería (Monto Fijo y Boleta):** Al registrar un pago, el backend asigna automáticamente el `monto_base` del concepto seleccionado y exige el **Código de Boleta Física** (`codigo_boleta`) entregado por el catequizando.
- **Zona Horaria (Hora Perú `UTC-5`):** La base de datos almacena marcas de tiempo en UTC; tanto la API (`_a_hora_peru` en `routers/rt_deps.py`) como el Dashboard (`ahora_peru` en `utils/api.py`) convierten automáticamente fechas, reportes, backups, horas límite de tardanza, vencimientos de códigos y filtros (*Hoy* / *Por fecha*) a **Hora Perú (UTC-5)**.
- **Formato de Token QR:** `CAT-{DNI}` (actualizado automáticamente si se corrige el DNI del catequizando).

---

## 5. Flujo de Seguridad y Control de Asistencia QR

```mermaid
sequenceDiagram
    actor Admin as Administrador (Web)
    actor Cat as Catequista / Admin (APK Staff)
    participant API as FastAPI (Render)
    participant DB as TiDB Cloud

    Admin->>API: POST /api/v1/admin/codigos-servicio<br/>(Tema 3, Mercedes, máx 4h, tardanza 15:15)
    API->>DB: Guarda código SRV-XXXXXX
    API-->>Admin: Retorna código activo

    Cat->>API: POST /api/v1/movil/login (DNI, Pass, SRV-XXXXXX o vacío si es Admin)
    API->>DB: Valida usuario, vigencia y colegio permitido
    API-->>Cat: Inicia turno bloqueado (o modo ADMIN-LIBRE con selectores)

    Cat->>API: POST /api/v1/asistencia (QR/DNI + SRV-XXXXXX + colegio_permitido)
    API->>DB: 1. Verifica código activo/no revocado (401 si no)<br/>2. Verifica colegio permitido — Código o Filtro Admin (403 si no)<br/>3. Anti-duplicado mismo día/evento (409)<br/>4. Evalúa Presente vs Tardanza (UTC-5)<br/>5. Consulta pendientes (Bautismo, Docs, Pagos)
    API-->>Cat: 200 OK + Colegio + Evento + Estado + Lista completa de pendientes
```

---

## 6. Seguridad y Control de Acceso (RBAC)

### Matriz de Permisos Web

| Rol | Resumen | Visualizador | Directorio | Asistencias | Tesorería | Secretaría | Grupos/Salones | Accesos Temp. | Usuarios | Backups |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Administrador / Coordinador** | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| **Vocal** | 🔑* | 🔑* | 🔑* | 🔑* | 🔑* | 🔑* | ❌ | ❌ | ❌ | ❌ |
| **Secretario / Secretaria** | ✅ | ✅ | ✅ | 🔑* | 🔑* | ✅ | ❌ | ❌ | ❌ | ❌ |
| **Tesorero / Tesorera** | ✅ | 🔑* | 🔑* | 🔑* | ✅ | 🔑* | ❌ | ❌ | ❌ | ❌ |
| **Catequista** | 🔑* | ✅ | 🔑* | 🔑* | 🔑* | 🔑* | ❌ | ❌ | ❌ | ❌ |

> *`🔑*`: Desbloqueable temporalmente en la sesión mediante una **Clave Temporal Web (`TMP-XXXXXX`)** generada por un Administrador (`24h`, `48h`, `7d` o `Indeterminado`, revocable en vivo).*

### Aislamiento en el Portal del Catequizando
- Acceso estrictamente de **solo lectura** mediante validación de DNI exacto (`/api/v1/portal/consulta/{dni}`).
- No expone listados globales ni permite operaciones de escritura (`POST`, `PUT`, `DELETE`).
- Manejo controlado de errores (`HTTP 404`) ante DNIs no registrados.

---

## 7. Módulos del Panel Web (`dashboard.py` + `views/`)

1. **📊 Resumen General (`vista_resumen.py`):**
   - Encabezado institucional, fecha actual en **Hora Perú (UTC-5)** y portada cacheada.
   - KPIs principales con filtro de **Asistencias Registradas** (*General*, *Hoy* y *Por fecha*).
   - **Gráficos Circulares (Dona) Interactivos (Altair)** en paleta franciscana: *Estado de Pagos por Concepto* y *Expedientes por Documento*.
   - **Panel de Alertas y Seguimiento** en 3 pestañas (*Pagos Pendientes*, *Documentos Faltantes/Observados* y *Baja Asistencia* configurable), con filtros combinables por **Colegio**, **Grupo**, concepto/documento y buscador, más exportación a Excel/PDF.
2. **🔎 Visualizador General (`vista_visualizador.py`):** Buscador unificado con botón **Buscar Ficha** (consulta en vivo sin caché) que muestra datos personales, grupo/salón, contactos, KPIs individuales y 5 pestañas detalladas (*Tema 1–26*, *Misa 1–30*, *Actividades*, *Pagos* con código de boleta y *Documentos*), con exportación.
3. **👥 Directorio de Catequizandos (`vista_directorio.py`):**
   - Registro y edición completa (DNI, colegio, bautismo, celular del joven y hasta 2 apoderados con parentesco).
   - Tabla aislada con `@st.fragment` y filtros combinables por buscador, colegio y bautismo.
   - **Carnet QR Individual (`85 x 54 mm`)** con franja superior en **Rojo Confirmación** (PDF o PNG) e **Impresión en Bloque A4 (10 por página)** en 3 modos (*Por Colegio/Grupo/Salón*, *Filtrados* o *Selección manual*) ordenados alfabéticamente por apellido.
4. **📋 Control de Asistencias (`vista_asistencias.py`):** Pestañas de Catequesis (26 temas), Misas (30 misas) y Actividades aisladas con `@st.fragment`, filtros combinables por evento, colegio, fecha en hora Perú y buscador, exportación y eliminación de registros erróneos.
5. **💰 Tesorería (`vista_tesoreria.py`):**
   - Catálogo anual de conceptos de pago con monto base fijo.
   - Registro de pagos con buscador en vivo por **DNI o nombre**, asignación automática de monto y campo obligatorio de **Código de Boleta Física** (`Efectivo`, `Yape`, `Transferencia`).
   - Historial con filtros combinables (*Concepto*, *Colegio*, *Grupo* y buscador), total recaudado filtrado, exportación y anulación.
6. **📁 Secretaría (`vista_secretaria.py`):** Catálogo de documentos requisito (obligatorios/opcionales), actualización de expedientes (`Entregado`, `Pendiente`, `Observado`) y consulta/exportación individual en vivo.
7. **🏫 Grupos y Salones (`vista_grupos.py` — *Admin*):** Asignación masiva por **rangos de letras (A–Z)** según la inicial del apellido (1 a 4 bloques con conteo en vivo) + **tabla editable tipo Excel** (`st.data_editor`) para ajustes puntuales.
8. **🔐 Accesos Temporales (`vista_admin.py` — *Admin*):** Emisión y revocación en vivo de **Códigos de Servicio APK (máx. 4h)** y **Claves Temporales Web**.
9. **👤 Gestión de Usuarios (`vista_admin.py` — *Admin*):** Creación y eliminación de cuentas del equipo parroquial con alta automática de roles.
10. **💾 Respaldo y Restauración (`vista_admin.py` — *Admin*):**
    - Exportación dual (`.json` técnico con `fecha_backup_peru` + `.xlsx` multi-hoja) con todos los campos extendidos.
    - Restauración transaccional desde `.json` respetando llaves foráneas sin sobrescribir registros existentes.
    - **Importación Masiva desde Excel (`.xlsx`):** Plantilla descargable con lectura como texto (`dtype=str`) para preservar DNIs y teléfonos.

---

## 8. Aplicaciones Móviles Android (Flutter)

### 8.1 App de Control y Escáner QR (`erp_movil_catequesis`) — *Equipo Parroquial*
- **Diseño Franciscano ("Paz y Bien"):** Interfaz en paleta café espresso, crema cálido y caramelo con ícono institucional generado vía `flutter_launcher_icons`.
- **Login con Turno y Modo Administrador:**
  - Catequistas y vocales ingresan con **Código de Servicio (`SRV-XXXXXX`)** bloqueado a un evento y colegio.
  - Administradores acceden en modo libre (`ADMIN-LIBRE`) con selectores en pantalla para **Tipo**, **Detalle** y **Colegio**.
- **Escáner QR + Búsqueda Manual:** Lectura continua de `CAT-{dni}` con flash, pausa, zoom y búsqueda manual por DNI o nombre si el joven olvidó su carnet.
- **Validaciones en Vivo:** Bloqueo estricto por colegio no permitido (`HTTP 403`), control anti-duplicados (`HTTP 409`, con confirmación opcional solo para Administradores) y cálculo automático de `Tardanza` en Hora Perú.
- **Modo Offline:** Encola escaneos localmente con su marca de tiempo original (`fecha_hora_cliente`) y sincroniza automáticamente al recuperar conexión sin pérdida ni duplicación de datos.
- **Historial Enriquecido:** Muestra los últimos 15 registros con colegio, evento, estado, método, hora y pendientes del catequizando (bautismo, documentos y pagos).

### 8.2 App Portal del Catequizando (`portal_catequizandos`) — *Jóvenes y Apoderados*
- **Consulta Directa por DNI:** Permite al catequizando (o a su apoderado) iniciar sesión únicamente con su **DNI de 8 dígitos**, recordando la sesión localmente mediante `shared_preferences`.
- **Carnet QR Digital (`qr_flutter`):** Renderiza en pantalla el código `CAT-{dni}` listo para ser escaneado en puerta en caso de olvido o deterioro del carnet impreso.
- **Estado Integral en Tiempo Real (Solo Lectura):**
  - Datos personales, colegio, grupo, salón y estado de bautismo.
  - Seguimiento de asistencias acumuladas (Catequesis, Misas y Actividades).
  - Estado de documentos requisito entregados, observados o pendientes.
  - Resumen de pagos realizados y saldo pendiente (`Debe S/`).
- **Identidad Visual:** Estética franciscana coherente con el ecosistema y lanzador Android configurado con la Tau sobre fondo `#F5EFE6`.

---

## 9. Referencia de Endpoints (API REST)

| Router | Método | Ruta | Descripción |
| :--- | :---: | :--- | :--- |
| **`rt_asistencias.py`** | `GET` | `/api/v1/health` | Verificación de estado y disponibilidad de la API. |
| | `POST` | `/api/v1/asistencia` | Registrar asistencia QR/Manual, validar `colegio_permitido` y devolver alertas. |
| | `GET` | `/api/v1/asistencias` | Listar asistencias en Hora Perú (`UTC-5`), filtrables por `tipo`. |
| | `DELETE` | `/api/v1/asistencias/{id_asis}` | Eliminar asistencia duplicada o errónea. |
| | `POST` | `/api/v1/movil/login` | Login de la APK de staff y validación de código de servicio. |
| | `GET` | `/api/v1/movil/catequizandos/buscar` | Búsqueda rápida para registro manual en APK de staff. |
| | `GET / POST / PUT` | `/api/v1/admin/codigos-servicio` | Gestión y revocación en vivo de códigos APK (máx. 4h). |
| **`rt_auth.py`** | `POST` | `/api/v1/admin/login` | Login del Dashboard Web. |
| | `GET / POST / DELETE` | `/api/v1/admin/usuarios` | Gestión de usuarios y roles. |
| | `GET / POST / PUT` | `/api/v1/admin/claves-temporales` | Gestión, validación y revocación de claves web. |
| **`rt_catequizandos.py`** | `GET` | `/api/v1/portal/consulta/{dni}` | Consulta en solo lectura para la APK `portal_catequizandos` (QR, asistencias, pagos y docs). |
| | `GET` | `/api/v1/catequizandos` | Listado del directorio con conteos de asistencia. |
| | `POST` | `/api/v1/catequizandos` | Crear catequizando y generar `qr_token`. |
| | `PUT` | `/api/v1/catequizandos/{id_cateq}` | Actualizar ficha completa. |
| | `DELETE` | `/api/v1/catequizandos/{id_cateq}` | Eliminar catequizando (protegido si tiene pagos). |
| | `GET` | `/api/v1/catequizandos/{id_cateq}/ficha-completa` | Ficha integral administrativa (asistencias, pagos con boleta y docs en hora Perú). |
| | `PUT` | `/api/v1/admin/catequizandos/asignar-masivo` | Asignación masiva de grupos y salones. |
| | `POST` | `/api/v1/admin/importar/catequizandos` | Importación masiva desde Excel. |
| **`rt_tesoreria.py`** | `GET / POST` | `/api/v1/tesoreria/conceptos` | Listar y crear conceptos de pago. |
| | `GET / POST` | `/api/v1/tesoreria/pagos` | Listar historial y registrar pagos con monto fijo automático y boleta. |
| | `DELETE` | `/api/v1/tesoreria/pagos/{id_pago}` | Anular/eliminar un pago. |
| **`rt_secretaria.py`** | `GET / POST / DELETE` | `/api/v1/secretaria/documentos` | Gestionar catálogo de documentos requisito. |
| | `POST` | `/api/v1/secretaria/expedientes` | Registrar o actualizar estado de documento. |
| | `GET` | `/api/v1/secretaria/expedientes/{dni}` | Consultar expediente completo de un alumno. |
| | `DELETE` | `/api/v1/secretaria/expedientes/{id_exp}` | Eliminar registro de expediente. |
| **`rt_dashboard.py`** | `GET` | `/api/v1/dashboard/resumen` | KPIs generales del panel. |
| | `GET` | `/api/v1/dashboard/alertas` | Deudores, docs faltantes y resumen de asistencias (incluye `Colegio` y `Grupo`). |
| | `GET` | `/api/v1/admin/backup/exportar` | Exportar respaldo completo en JSON (con campos extendidos y hora Perú). |
| | `POST` | `/api/v1/admin/backup/restaurar` | Restaurar respaldo JSON en orden relacional. |

---

## 10. Despliegue y Mantenimiento

### Backend y Panel Web (GitHub → Render & Streamlit Cloud)
Cada `git push` a la rama principal despliega automáticamente los cambios tanto en **Render** (API) como en **Streamlit Cloud** (Dashboard):
```powershell
git add -A
git commit -m "Descripción del cambio"
git push origin main
```

### Compilación de las APKs (Flutter)

**1. App de Control y Escáner QR (`erp_movil_catequesis`):**
```powershell
flutter analyze
flutter build apk --release
```

**2. App Portal del Catequizando (`portal_catequizandos`):**
```powershell
flutter pub get
dart run flutter_launcher_icons
flutter build apk --release
```

En ambos proyectos, el instalador generado se ubica en `build/app/outputs/flutter-apk/app-release.apk`.

### Recomendaciones Operativas
- Realizar un **Backup Técnico (`.json`)** semanal desde `💾 Respaldo y Restauración` y guardarlo en almacenamiento externo.
- Antes de iniciar una jornada de registro masivo (catequesis o misa), abrir `/api/v1/health` o iniciar sesión en el Dashboard 1 minuto antes para despertar la instancia de Render y evitar demoras en el primer escaneo.
- Generar los **Códigos de Servicio APK** unos minutos antes de cada sesión indicando siempre el **Tema/Misa**, el **Colegio** y la **hora límite de tardanza**.
- En Tesorería, verificar siempre que el **Código de Boleta Física** coincida con el talonario antes de guardar el pago.
- Usar el botón **🔄 Actualizar datos** en el Sidebar del Dashboard si se requiere visualizar al instante registros recién escaneados en puerta sin esperar el ciclo de caché de 45 segundos.