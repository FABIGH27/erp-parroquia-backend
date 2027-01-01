from datetime import datetime, timezone
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    TIMESTAMP,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database import Base


def _ahora_utc_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Rol(Base):
    __tablename__ = "roles"

    id_rol = Column(Integer, primary_key=True, autoincrement=True)
    nombre_rol = Column(String(50), unique=True, nullable=False)
    nivel_acceso = Column(Integer, nullable=False)

    usuarios = relationship("Usuario", back_populates="rol")


class Usuario(Base):
    __tablename__ = "usuarios"

    id_usuario = Column(Integer, primary_key=True, autoincrement=True)
    id_rol = Column(Integer, ForeignKey("roles.id_rol", ondelete="RESTRICT"), nullable=False)
    dni = Column(String(8), unique=True, nullable=False)
    nombres = Column(String(150), nullable=False)
    password_hash = Column(String(255), nullable=False)
    estado = Column(Boolean, default=True)

    rol = relationship("Rol", back_populates="usuarios")


class Catequizando(Base):
    __tablename__ = "catequizandos"
    __table_args__ = (
        UniqueConstraint("dni", "anio_ciclo", name="uq_cateq_dni_anio"),
        UniqueConstraint("qr_token", "anio_ciclo", name="uq_cateq_qr_anio"),
    )

    id_cateq = Column(Integer, primary_key=True, autoincrement=True)
    dni = Column(String(8), nullable=False)
    nombres = Column(String(100), nullable=False)
    apellidos = Column(String(100), nullable=False)
    qr_token = Column(String(64), nullable=True)
    colegio = Column(String(60), nullable=True)  # Mercedes, Politécnico, etc.
    estado_bautismo = Column(String(30), default="Bautizado")  # "Bautizado" o "Por bautizar"
    celular_joven = Column(String(20), nullable=True)
    celular_apoderado_1 = Column(String(20), nullable=True)
    parentesco_apoderado_1 = Column(String(40), nullable=True)  # Ej: Mamá, Papá, Tía...
    celular_apoderado_2 = Column(String(20), nullable=True)
    parentesco_apoderado_2 = Column(String(40), nullable=True)
    grupo = Column(String(20), nullable=True)  # Ej: "Grupo A", "Grupo B", "Grupo C", "Grupo D"
    salon = Column(String(20), nullable=True)  # Ej: "Salón 1", "Salón 2", "Salón 3", "Salón 4"
    anio_ciclo = Column(Integer, default=2026, nullable=False, index=True)
    pin_hash = Column(String(255), nullable=True)
    foto_key = Column(String(255), nullable=True)
    foto_nombre = Column(String(150), nullable=True)
    foto_mime = Column(String(80), nullable=True)
    foto_tamano = Column(Integer, nullable=True)
    foto_bloqueada = Column(Boolean, default=False, nullable=False)
    foto_cambios_app = Column(Integer, default=0, nullable=False)


class Asistencia(Base):
    __tablename__ = "asistencias"
    __table_args__ = (
        UniqueConstraint(
            "id_cateq",
            "anio_ciclo",
            "tipo_asistencia",
            "detalle_evento",
            name="uq_asistencia_evento",
        ),
    )

    id_asis = Column(Integer, primary_key=True, autoincrement=True)
    id_cateq = Column(Integer, ForeignKey("catequizandos.id_cateq", ondelete="CASCADE"), nullable=False)
    id_usuario = Column(Integer, ForeignKey("usuarios.id_usuario", ondelete="RESTRICT"), nullable=False)
    fecha_hora = Column(DateTime(timezone=True), server_default=func.now())
    estado = Column(String(20), default="Presente")
    catequizando = relationship("Catequizando")
    tipo_asistencia = Column(String(50), default="Catequesis", nullable=False)
    detalle_evento = Column(String(100), nullable=True)
    metodo_registro = Column(String(20), default="QR")  # "QR" o "Manual"
    anio_ciclo = Column(Integer, default=2026, nullable=False, index=True)


class ConceptoPago(Base):
    __tablename__ = "conceptos_pago"
    __table_args__ = (
        UniqueConstraint("nombre_conc", "anio_ciclo", name="uq_concepto_nombre_anio"),
    )

    id_concepto = Column(Integer, primary_key=True, autoincrement=True)
    nombre_conc = Column(String(100), nullable=False)
    monto_base = Column(Numeric(10, 2), nullable=False)
    anio_ciclo = Column(Integer, default=2026, nullable=False, index=True)


class Pago(Base):
    __tablename__ = "pagos"
    __table_args__ = (
        UniqueConstraint(
            "id_cateq",
            "id_concepto",
            "anio_ciclo",
            name="uq_pago_concepto_promocion",
        ),
    )

    id_pago = Column(BigInteger, primary_key=True, autoincrement=True)
    id_cateq = Column(Integer, ForeignKey("catequizandos.id_cateq", ondelete="RESTRICT"), nullable=False)
    id_usuario = Column(Integer, ForeignKey("usuarios.id_usuario", ondelete="RESTRICT"), nullable=False)
    id_concepto = Column(Integer, ForeignKey("conceptos_pago.id_concepto", ondelete="RESTRICT"), nullable=False)
    monto = Column(Numeric(10, 2), nullable=False)
    codigo_boleta = Column(String(50), nullable=True)
    metodo_pago = Column(Enum("Efectivo", "Yape", "Transferencia"), nullable=False)
    fecha_hora = Column(TIMESTAMP, server_default=func.now())
    anio_ciclo = Column(Integer, default=2026, nullable=False, index=True)
    archivo_key = Column(String(255), nullable=True)
    archivo_nombre = Column(String(150), nullable=True)
    archivo_mime = Column(String(80), nullable=True)
    archivo_tamano = Column(Integer, nullable=True)


class DocumentoRequisito(Base):
    __tablename__ = "documentos_requisito"

    id_doc = Column(Integer, primary_key=True, autoincrement=True)
    nombre_doc = Column(String(100), unique=True, nullable=False)
    es_obligatorio = Column(Boolean, default=True)


class Expediente(Base):
    __tablename__ = "expedientes"

    id_exp = Column(BigInteger, primary_key=True, autoincrement=True)
    id_cateq = Column(Integer, ForeignKey("catequizandos.id_cateq", ondelete="CASCADE"), nullable=False)
    id_doc = Column(Integer, ForeignKey("documentos_requisito.id_doc", ondelete="RESTRICT"), nullable=False)
    id_usuario = Column(Integer, ForeignKey("usuarios.id_usuario", ondelete="RESTRICT"), nullable=False)
    estado = Column(Enum("Entregado", "Pendiente", "Observado"), nullable=False)
    observacion = Column(String(255), nullable=True)
    fecha_rec = Column(TIMESTAMP, nullable=True, default=None)
    anio_ciclo = Column(Integer, default=2026, nullable=False, index=True)
    archivo_key = Column(String(255), nullable=True)
    archivo_nombre = Column(String(150), nullable=True)
    archivo_mime = Column(String(80), nullable=True)
    archivo_tamano = Column(Integer, nullable=True)


class ClaveTemporal(Base):
    __tablename__ = "claves_temporales"

    id_clave = Column(Integer, primary_key=True, index=True)
    codigo = Column(String(50), unique=True, nullable=False)
    modulos_permitidos = Column(String(255), nullable=False, default="directorio,asistencias")
    solo_lectura = Column(Boolean, default=True, nullable=False)
    fecha_expiracion = Column(DateTime, nullable=True)
    activa = Column(Boolean, default=True, nullable=False)
    creado_en = Column(DateTime, default=func.now())


class CodigoServicio(Base):
    __tablename__ = "codigos_servicio"

    id_codigo = Column(Integer, primary_key=True, index=True)
    codigo = Column(String(20), unique=True, nullable=False, index=True)
    tipo_asistencia = Column(String(50), nullable=False)
    detalle_evento = Column(String(100), nullable=True)
    hora_limite_tardanza = Column(String(5), nullable=True)  # Formato "HH:MM" hora Perú, ej: "15:15"
    creado_en = Column(DateTime, default=_ahora_utc_naive)
    expira_en = Column(DateTime, nullable=False)
    activo = Column(Boolean, default=True)
    colegio_permitido = Column(String(60), default="Todos")  # "Todos" o un colegio específico
    anio_ciclo = Column(Integer, default=2026, nullable=False, index=True)


class HistorialEscaneo(Base):
    __tablename__ = "historial_escaneos"

    id_hist = Column(Integer, primary_key=True, index=True, autoincrement=True)
    id_usuario = Column(Integer, ForeignKey("usuarios.id_usuario"), nullable=True)
    codigo_servicio = Column(String(30), nullable=True)
    identificador = Column(String(60), nullable=False)
    nombre_alumno = Column(String(120), nullable=True)
    colegio_alumno = Column(String(60), nullable=True)
    tipo_asistencia = Column(String(40), nullable=True)
    detalle_evento = Column(String(60), nullable=True)
    resultado = Column(String(30), nullable=False)  # Presente, Tardanza, Duplicado, Bloqueado - Colegio, No encontrado, Código inválido
    motivo = Column(String(200), nullable=True)
    metodo_registro = Column(String(20), default="QR")
    fue_offline = Column(Boolean, default=False)
    fecha_hora = Column(DateTime, default=_ahora_utc_naive)
    anio_ciclo = Column(Integer, default=2026, nullable=False, index=True)


class ConfiguracionSistema(Base):
    __tablename__ = "configuracion_sistema"

    clave = Column(String(50), primary_key=True)
    valor = Column(String(100), nullable=False)


class PortalRateLimit(Base):
    __tablename__ = "portal_rate_limits"

    clave = Column(String(120), primary_key=True)
    intentos = Column(Integer, default=0, nullable=False)
    ventana_inicio = Column(DateTime, nullable=False)
    bloqueado_hasta = Column(DateTime, nullable=True)
    actualizado_en = Column(DateTime, default=_ahora_utc_naive, nullable=False, index=True)