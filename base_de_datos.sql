-- ==============================================================================
-- ESQUEMA EN PRODUCCIÓN (erp_parroquia - TiDB Cloud / 12 tablas, 98 columnas)
-- Sincronizado con models.py, columnas de Cloudflare R2, observacion, permisos TMP-* e índices UNIQUE.
-- ==============================================================================
CREATE DATABASE IF NOT EXISTS erp_parroquia
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;
USE erp_parroquia;

-- ==============================================================================
-- 1. MÓDULO DE SEGURIDAD (RBAC, CLAVES WEB Y CONFIGURACIÓN)
-- ==============================================================================

CREATE TABLE IF NOT EXISTS roles (
    id_rol INT AUTO_INCREMENT PRIMARY KEY,
    nombre_rol VARCHAR(50) UNIQUE NOT NULL,
    nivel_acceso INT NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS usuarios (
    id_usuario INT AUTO_INCREMENT PRIMARY KEY,
    id_rol INT NOT NULL,
    dni VARCHAR(8) UNIQUE NOT NULL,
    nombres VARCHAR(150) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    estado TINYINT(1) NULL DEFAULT 1,
    FOREIGN KEY (id_rol) REFERENCES roles(id_rol) ON DELETE RESTRICT
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS claves_temporales (
    id_clave INT AUTO_INCREMENT PRIMARY KEY,
    codigo VARCHAR(50) UNIQUE NOT NULL,
    modulos_permitidos VARCHAR(255) NOT NULL DEFAULT 'directorio,asistencias',
    solo_lectura TINYINT(1) NOT NULL DEFAULT 1,
    fecha_expiracion DATETIME NULL,
    activa TINYINT(1) NOT NULL DEFAULT 1,
    creado_en DATETIME NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS configuracion_sistema (
    clave VARCHAR(50) PRIMARY KEY,
    valor VARCHAR(100) NOT NULL
) ENGINE=InnoDB;

-- ==============================================================================
-- 2. MÓDULO LOGÍSTICO, ASISTENCIA Y AUDITORÍA MÓVIL
-- ==============================================================================

CREATE TABLE IF NOT EXISTS catequizandos (
    id_cateq INT AUTO_INCREMENT PRIMARY KEY,
    dni VARCHAR(8) NOT NULL,
    nombres VARCHAR(100) NOT NULL,
    apellidos VARCHAR(100) NOT NULL,
    qr_token VARCHAR(64) NULL,
    colegio VARCHAR(60) NULL,
    estado_bautismo VARCHAR(30) NULL DEFAULT 'Bautizado',
    celular_joven VARCHAR(20) NULL,
    celular_apoderado_1 VARCHAR(20) NULL,
    parentesco_apoderado_1 VARCHAR(40) NULL,
    celular_apoderado_2 VARCHAR(20) NULL,
    parentesco_apoderado_2 VARCHAR(40) NULL,
    grupo VARCHAR(20) NULL,
    salon VARCHAR(20) NULL,
    anio_ciclo INT NOT NULL DEFAULT 2026,
    UNIQUE KEY uq_cateq_dni_anio (dni, anio_ciclo),
    UNIQUE KEY uq_cateq_qr_anio (qr_token, anio_ciclo),
    INDEX ix_catequizandos_anio_ciclo (anio_ciclo)
) ENGINE=InnoDB;

-- En una BD existente con datos de prueba de 2026, agrega uq_asistencia_evento
-- únicamente después de limpiar duplicados no nulos.
CREATE TABLE IF NOT EXISTS asistencias (
    id_asis INT AUTO_INCREMENT PRIMARY KEY,
    id_cateq INT NOT NULL,
    id_usuario INT NOT NULL,
    fecha_hora DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
    estado VARCHAR(20) NULL DEFAULT 'Presente',
    tipo_asistencia VARCHAR(50) NOT NULL DEFAULT 'Catequesis',
    detalle_evento VARCHAR(100) NULL,
    metodo_registro VARCHAR(20) NULL DEFAULT 'QR',
    anio_ciclo INT NOT NULL DEFAULT 2026,
    UNIQUE KEY uq_asistencia_evento (id_cateq, anio_ciclo, tipo_asistencia, detalle_evento),
    INDEX ix_asistencias_anio_ciclo (anio_ciclo),
    FOREIGN KEY (id_cateq) REFERENCES catequizandos(id_cateq) ON DELETE CASCADE,
    FOREIGN KEY (id_usuario) REFERENCES usuarios(id_usuario) ON DELETE RESTRICT
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS codigos_servicio (
    id_codigo INT AUTO_INCREMENT PRIMARY KEY,
    codigo VARCHAR(20) UNIQUE NOT NULL,
    tipo_asistencia VARCHAR(50) NOT NULL,
    detalle_evento VARCHAR(100) NULL,
    hora_limite_tardanza VARCHAR(5) NULL,
    creado_en DATETIME NULL,
    expira_en DATETIME NOT NULL,
    activo TINYINT(1) NULL DEFAULT 1,
    colegio_permitido VARCHAR(60) NULL DEFAULT 'Todos',
    anio_ciclo INT NOT NULL DEFAULT 2026,
    INDEX ix_codigos_servicio_anio_ciclo (anio_ciclo)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS historial_escaneos (
    id_hist INT AUTO_INCREMENT PRIMARY KEY,
    id_usuario INT NULL,
    codigo_servicio VARCHAR(30) NULL,
    identificador VARCHAR(60) NOT NULL,
    nombre_alumno VARCHAR(120) NULL,
    colegio_alumno VARCHAR(60) NULL,
    tipo_asistencia VARCHAR(40) NULL,
    detalle_evento VARCHAR(60) NULL,
    resultado VARCHAR(30) NOT NULL,
    motivo VARCHAR(200) NULL,
    metodo_registro VARCHAR(20) NULL DEFAULT 'QR',
    fue_offline TINYINT(1) NULL DEFAULT 0,
    fecha_hora DATETIME NULL,
    anio_ciclo INT NOT NULL DEFAULT 2026,
    INDEX ix_historial_escaneos_anio_ciclo (anio_ciclo),
    FOREIGN KEY (id_usuario) REFERENCES usuarios(id_usuario)
) ENGINE=InnoDB;

-- ==============================================================================
-- 3. MÓDULO DE TESORERÍA
-- ==============================================================================

CREATE TABLE IF NOT EXISTS conceptos_pago (
    id_concepto INT AUTO_INCREMENT PRIMARY KEY,
    nombre_conc VARCHAR(100) NOT NULL,
    monto_base DECIMAL(10,2) NOT NULL,
    anio_ciclo INT NOT NULL DEFAULT 2026,
    UNIQUE KEY uq_concepto_nombre_anio (nombre_conc, anio_ciclo),
    INDEX ix_conceptos_pago_anio_ciclo (anio_ciclo)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS pagos (
    id_pago BIGINT AUTO_INCREMENT PRIMARY KEY,
    id_cateq INT NOT NULL,
    id_usuario INT NOT NULL,
    id_concepto INT NOT NULL,
    monto DECIMAL(10,2) NOT NULL,
    metodo_pago ENUM('Efectivo','Yape','Transferencia') NOT NULL,
    fecha_hora TIMESTAMP NULL DEFAULT CURRENT_TIMESTAMP,
    codigo_boleta VARCHAR(50) NULL,
    anio_ciclo INT NOT NULL DEFAULT 2026,
    archivo_key VARCHAR(255) NULL,
    archivo_nombre VARCHAR(150) NULL,
    archivo_mime VARCHAR(80) NULL,
    archivo_tamano INT NULL,
    UNIQUE KEY uq_pago_concepto_promocion (id_cateq, id_concepto, anio_ciclo),
    INDEX ix_pagos_anio_ciclo (anio_ciclo),
    FOREIGN KEY (id_cateq) REFERENCES catequizandos(id_cateq) ON DELETE RESTRICT,
    FOREIGN KEY (id_usuario) REFERENCES usuarios(id_usuario) ON DELETE RESTRICT,
    FOREIGN KEY (id_concepto) REFERENCES conceptos_pago(id_concepto) ON DELETE RESTRICT
) ENGINE=InnoDB;

-- ==============================================================================
-- 4. MÓDULO DE SECRETARÍA
-- ==============================================================================

CREATE TABLE IF NOT EXISTS documentos_requisito (
    id_doc INT AUTO_INCREMENT PRIMARY KEY,
    nombre_doc VARCHAR(100) UNIQUE NOT NULL,
    es_obligatorio TINYINT(1) NULL DEFAULT 1
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS expedientes (
    id_exp BIGINT AUTO_INCREMENT PRIMARY KEY,
    id_cateq INT NOT NULL,
    id_doc INT NOT NULL,
    id_usuario INT NOT NULL,
    estado ENUM('Entregado','Pendiente','Observado') NOT NULL,
    observacion VARCHAR(255) NULL,
    fecha_rec TIMESTAMP NULL DEFAULT NULL,
    anio_ciclo INT NOT NULL DEFAULT 2026,
    archivo_key VARCHAR(255) NULL,
    archivo_nombre VARCHAR(150) NULL,
    archivo_mime VARCHAR(80) NULL,
    archivo_tamano INT NULL,
    INDEX ix_expedientes_anio_ciclo (anio_ciclo),
    FOREIGN KEY (id_cateq) REFERENCES catequizandos(id_cateq) ON DELETE CASCADE,
    FOREIGN KEY (id_doc) REFERENCES documentos_requisito(id_doc) ON DELETE RESTRICT,
    FOREIGN KEY (id_usuario) REFERENCES usuarios(id_usuario) ON DELETE RESTRICT
) ENGINE=InnoDB;

-- ==============================================================================
-- 5. DATOS INICIALES (SEEDERS ALINEADOS CON rt_deps.ROLES_OFICIALES)
-- ==============================================================================

-- Se inserta por nombre_rol (UNIQUE) para evitar choques de id_rol en BDs ya creadas.
INSERT IGNORE INTO roles (nombre_rol, nivel_acceso) VALUES
('Administrador', 1),
('Coordinador', 2),
('Secretario', 3),
('Tesorero', 3),
('Catequista', 4),
('Vocal', 5);

-- Nota: En BDs antiguas donde Secretario quedó con nivel_acceso = 2,
-- routers/rt_deps.py igualmente aplica la jerarquía oficial definida en ROLES_OFICIALES.
-- Si deseas alinear el valor en tabla manualmente:
-- UPDATE roles SET nivel_acceso = 3 WHERE nombre_rol = 'Secretario';
-- UPDATE roles SET nivel_acceso = 5 WHERE nombre_rol = 'Vocal';

INSERT IGNORE INTO configuracion_sistema (clave, valor) VALUES
('anio_activo', '2026');

-- Nota sobre la cuenta interna '00000001' (Sistema Escaner):
-- Si existe en la tabla usuarios para historial legado, el backend bloquea su inicio
-- de sesión en Web y APK y rechaza cualquier token asociado a ese DNI.