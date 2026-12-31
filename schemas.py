from decimal import Decimal
from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class AsistenciaQRRequest(BaseModel):
    qr_token: Optional[str] = None
    dni: Optional[str] = None
    tipo_asistencia: str = "Catequesis"
    detalle_evento: Optional[str] = None
    id_usuario: Optional[int] = None            # Ignorado en servidor (usa JWT)
    metodo_registro: str = "QR"                 # "QR" o "Manual"
    codigo_servicio: Optional[str] = None       # Código de turno de 4h
    fecha_hora_cliente: Optional[str] = None    # Para sincronizar cola offline
    colegio_permitido: Optional[str] = "Todos"


class ConceptoPagoCreate(BaseModel):
    nombre_conc: str = Field(..., max_length=100, examples=["Matrícula Catequesis 2026"])
    monto_base: Decimal = Field(..., gt=0, examples=[50.00])


class PagoCreate(BaseModel):
    dni_catequizando: str = Field(..., max_length=12)
    id_concepto: int
    monto: Optional[Decimal] = None             # Ignorado en servidor (usa monto_base fijo)
    codigo_boleta: Optional[str] = Field(default=None, max_length=50)
    metodo_pago: str = Field(..., max_length=30)
    id_usuario: Optional[int] = None            # Ignorado en servidor (usa JWT)


class DocumentoRequisitoCreate(BaseModel):
    nombre_doc: str = Field(..., max_length=100, examples=["Partida de Bautismo"])
    es_obligatorio: bool = Field(default=True)


class ExpedienteCreate(BaseModel):
    dni_catequizando: str = Field(..., min_length=8, max_length=8, examples=["24216557"])
    id_doc: int = Field(..., examples=[1])
    estado: Literal["Entregado", "Pendiente", "Observado"]
    observacion: Optional[str] = Field(default=None, max_length=255)
    id_usuario: Optional[int] = Field(default=None, description="Ignorado en servidor (usa JWT)")


class CatequizandoCreate(BaseModel):
    dni: str
    nombres: str
    apellidos: str
    colegio: Optional[str] = "Particulares"
    estado_bautismo: Optional[str] = "Bautizado"
    celular_joven: Optional[str] = None
    celular_apoderado_1: Optional[str] = None
    parentesco_apoderado_1: Optional[str] = None
    celular_apoderado_2: Optional[str] = None
    parentesco_apoderado_2: Optional[str] = None
    grupo: Optional[str] = None
    salon: Optional[str] = None


class CatequizandoUpdate(BaseModel):
    dni: str
    nombres: str
    apellidos: str
    colegio: Optional[str] = "Particulares"
    estado_bautismo: Optional[str] = "Bautizado"
    celular_joven: Optional[str] = None
    celular_apoderado_1: Optional[str] = None
    parentesco_apoderado_1: Optional[str] = None
    celular_apoderado_2: Optional[str] = None
    parentesco_apoderado_2: Optional[str] = None
    grupo: Optional[str] = None
    salon: Optional[str] = None


class ClaveTemporalCreate(BaseModel):
    duracion: str  # "24h", "48h", "7d", "indeterminado"
    modulos_permitidos: List[str] = Field(default_factory=lambda: ["directorio", "asistencias"])
    solo_lectura: bool = True


class ClaveTemporalValidar(BaseModel):
    codigo: str = Field(..., max_length=50)


class UsuarioCreate(BaseModel):
    dni: str = Field(..., min_length=8, max_length=8)
    nombre: str = Field(..., max_length=150)
    password: str = Field(..., min_length=6, max_length=72)
    rol: str = Field(..., max_length=50)


class CodigoServicioCreate(BaseModel):
    tipo_asistencia: str = Field(..., max_length=50)
    detalle_evento: Optional[str] = Field(default=None, max_length=100)
    duracion_horas: int = 4                     # Máximo 4 horas
    hora_limite_tardanza: Optional[str] = Field(default=None, max_length=5)  # Ej: "15:15" o None
    colegio_permitido: Optional[str] = Field(default="Todos", max_length=60)


class LoginMovilRequest(BaseModel):
    dni: str = Field(..., max_length=12)
    password: str = Field(..., max_length=128)
    codigo_servicio: Optional[str] = Field(default=None, max_length=30)


class AsignacionMasivaItem(BaseModel):
    id_cateq: int
    grupo: Optional[str] = Field(default=None, max_length=20)
    salon: Optional[str] = Field(default=None, max_length=20)


# Se mantienen por compatibilidad si algún endpoint aún los referencia
class ExpedienteArchivoResponse(BaseModel):
    mensaje: str
    id_exp: int
    estado: str
    archivo_nombre: Optional[str] = None
    archivo_mime: Optional[str] = None
    archivo_tamano: Optional[int] = None


class ExpedienteUrlResponse(BaseModel):
    url: str
    expira_en_seg: int
    archivo_nombre: str
    archivo_mime: str
    archivo_tamano: int


class ArchivoAdjuntoResponse(BaseModel):
    mensaje: str
    id_registro: int
    estado: Optional[str] = None
    archivo_nombre: Optional[str] = None
    archivo_mime: Optional[str] = None
    archivo_tamano: Optional[int] = None


class ArchivoUrlResponse(BaseModel):
    url: str
    expira_en_seg: int
    archivo_nombre: str
    archivo_mime: str
    archivo_tamano: int