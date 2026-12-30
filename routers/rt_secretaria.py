from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
import models
import schemas
from database import get_db
from routers.rt_deps import (
    _a_hora_peru,
    calcular_permisos_efectivos,
    obtener_anio_activo,
    obtener_usuario_actual,
    requerir_modulo,
)

router = APIRouter(dependencies=[Depends(obtener_usuario_actual)])


def _requerir_secretaria_o_resumen_leer(
    usuario: models.Usuario = Depends(obtener_usuario_actual),
):
    permisos = calcular_permisos_efectivos(usuario)
    if "leer" in permisos.get("secretaria", []) or "leer" in permisos.get("resumen", []):
        return usuario
    if getattr(usuario, "tmp_expirada", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tu clave temporal expiró o fue revocada. Solicita una nueva o vuelve a iniciar sesión.",
        )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="No tienes permiso de lectura para consultar el catálogo de documentos.",
    )


@router.post("/api/v1/secretaria/documentos", tags=["Secretaría"])
def crear_documento_requisito(
    doc: schemas.DocumentoRequisitoCreate,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("secretaria", "escribir")),
):
    nombre_limpio = (doc.nombre_doc or "").strip()
    if not nombre_limpio:
        raise HTTPException(status_code=400, detail="Ingresa el nombre del documento.")

    existe = db.query(models.DocumentoRequisito).filter(
        models.DocumentoRequisito.nombre_doc == nombre_limpio
    ).first()
    if existe:
        raise HTTPException(status_code=400, detail="Ese documento requisito ya existe.")

    nuevo = models.DocumentoRequisito(
        nombre_doc=nombre_limpio,
        es_obligatorio=doc.es_obligatorio,
    )
    db.add(nuevo)
    db.commit()
    db.refresh(nuevo)
    return {"mensaje": "Documento creado", "id_doc": nuevo.id_doc, "nombre_doc": nuevo.nombre_doc}


@router.get("/api/v1/secretaria/documentos", tags=["Secretaría"])
def listar_documentos_requisito(
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(_requerir_secretaria_o_resumen_leer),
):
    return db.query(models.DocumentoRequisito).all()


@router.delete("/api/v1/secretaria/documentos/{id_doc}", tags=["Secretaría"])
def eliminar_documento_requisito(
    id_doc: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("secretaria", "eliminar")),
):
    doc = db.query(models.DocumentoRequisito).filter(models.DocumentoRequisito.id_doc == id_doc).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Documento no encontrado.")
    try:
        db.delete(doc)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail="No se puede eliminar porque ya hay catequizandos con este documento registrado.",
        )
    return {"mensaje": "Documento eliminado del catálogo."}


@router.post("/api/v1/secretaria/expedientes", tags=["Secretaría"])
def registrar_o_actualizar_expediente(
    exp: schemas.ExpedienteCreate,
    db: Session = Depends(get_db),
    usuario_actual: models.Usuario = Depends(requerir_modulo("secretaria", "escribir")),
):
    anio_actual = obtener_anio_activo(db)
    alumno = db.query(models.Catequizando).filter(
        models.Catequizando.dni == exp.dni_catequizando.strip(),
        models.Catequizando.anio_ciclo == anio_actual,
    ).first()
    if not alumno:
        raise HTTPException(
            status_code=404,
            detail=f"Catequizando no encontrado con ese DNI en la promoción activa ({anio_actual}).",
        )

    documento = db.query(models.DocumentoRequisito).filter(
        models.DocumentoRequisito.id_doc == exp.id_doc
    ).first()
    if not documento:
        raise HTTPException(status_code=404, detail="Documento requisito no encontrado.")

    registro = db.query(models.Expediente).filter(
        models.Expediente.id_cateq == alumno.id_cateq,
        models.Expediente.id_doc == documento.id_doc,
    ).first()

    fecha_recepcion = func.now() if exp.estado == "Entregado" else None

    if registro:
        registro.estado = exp.estado
        registro.id_usuario = usuario_actual.id_usuario
        registro.fecha_rec = fecha_recepcion
        accion = "actualizado"
    else:
        registro = models.Expediente(
            id_cateq=alumno.id_cateq,
            id_doc=documento.id_doc,
            id_usuario=usuario_actual.id_usuario,
            estado=exp.estado,
            fecha_rec=fecha_recepcion,
            anio_ciclo=alumno.anio_ciclo,
        )
        db.add(registro)
        accion = "registrado"

    db.commit()
    db.refresh(registro)

    return {
        "mensaje": f"Expediente {accion} correctamente",
        "alumno": f"{alumno.nombres} {alumno.apellidos}",
        "documento": documento.nombre_doc,
        "estado": registro.estado,
        "fecha_rec": _a_hora_peru(registro.fecha_rec),
    }


@router.get("/api/v1/secretaria/expedientes/{dni}", tags=["Secretaría"])
def consultar_expediente_alumno(
    dni: str,
    anio: int | None = None,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("secretaria", "leer")),
):
    anio_obj = anio or obtener_anio_activo(db)
    alumno = db.query(models.Catequizando).filter(
        models.Catequizando.dni == dni.strip(),
        models.Catequizando.anio_ciclo == anio_obj,
    ).first()
    if not alumno:
        raise HTTPException(
            status_code=404,
            detail=f"Catequizando no encontrado en la promoción {anio_obj}.",
        )

    registros = (
        db.query(
            models.Expediente.id_exp,
            models.DocumentoRequisito.nombre_doc,
            models.DocumentoRequisito.es_obligatorio,
            models.Expediente.estado,
            models.Expediente.fecha_rec,
            models.Usuario.nombres.label("registrado_por"),
        )
        .join(models.DocumentoRequisito, models.Expediente.id_doc == models.DocumentoRequisito.id_doc)
        .outerjoin(models.Usuario, models.Expediente.id_usuario == models.Usuario.id_usuario)
        .filter(models.Expediente.id_cateq == alumno.id_cateq)
        .all()
    )

    return {
        "dni": alumno.dni,
        "alumno": f"{alumno.nombres} {alumno.apellidos}",
        "documentos": [
            {
                "id_exp": r.id_exp,
                "documento": r.nombre_doc,
                "obligatorio": r.es_obligatorio,
                "estado": r.estado,
                "fecha_recepcion": _a_hora_peru(r.fecha_rec),
                "registrado_por": r.registrado_por or "Sistema",
            }
            for r in registros
        ],
    }


@router.delete("/api/v1/secretaria/expedientes/{id_exp}", tags=["Secretaría"])
def eliminar_expediente(
    id_exp: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("secretaria", "eliminar")),
):
    exp = db.query(models.Expediente).filter(models.Expediente.id_exp == id_exp).first()
    if not exp:
        raise HTTPException(status_code=404, detail="Registro de expediente no encontrado.")

    anio_actual = obtener_anio_activo(db)
    if exp.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este expediente pertenece a la promoción {exp.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {exp.anio_ciclo} si necesitas eliminarlo."
            ),
        )

    db.delete(exp)
    db.commit()
    return {"mensaje": "Registro eliminado correctamente."}