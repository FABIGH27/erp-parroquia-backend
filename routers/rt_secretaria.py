import re
from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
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
from utils_r2 import (
    MAX_ARCHIVO_BYTES,
    construir_key_archivo,
    descargar_objeto_r2,
    eliminar_objeto_r2,
    generar_url_firmada_lectura,
    procesar_archivo_adjunto,
    resumen_estado_r2,
    subir_objeto_r2,
    verificar_cuota_r2,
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


@router.get("/api/v1/secretaria/r2/estado", tags=["Secretaría"])
def estado_almacenamiento_r2(
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("secretaria", "leer")),
):
    return resumen_estado_r2(db)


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
    obs_limpia = (exp.observacion or "").strip() or None
    if exp.estado == "Observado":
        if not obs_limpia:
            raise HTTPException(
                status_code=400,
                detail="Indica el motivo de la observación (ej: falta firma del párroco o documento ilegible).",
            )
    else:
        obs_limpia = None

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

    if registro:
        # Si ya estaba entregado con fecha registrada, conservar fecha y usuario originales
        if (
            registro.estado == "Entregado"
            and exp.estado == "Entregado"
            and registro.fecha_rec is not None
        ):
            if registro.observacion is not None:
                registro.observacion = None
                db.commit()
            return {
                "mensaje": "El expediente ya estaba como 'Entregado'; se conservó la fecha original de recepción.",
                "id_exp": registro.id_exp,
                "alumno": f"{alumno.nombres} {alumno.apellidos}",
                "documento": documento.nombre_doc,
                "estado": registro.estado,
                "observacion": None,
                "fecha_rec": _a_hora_peru(registro.fecha_rec),
                "tiene_archivo": bool(registro.archivo_key),
            }

        registro.estado = exp.estado
        registro.observacion = obs_limpia
        registro.id_usuario = usuario_actual.id_usuario
        registro.fecha_rec = func.now() if exp.estado == "Entregado" else None
        accion = "actualizado"
    else:
        registro = models.Expediente(
            id_cateq=alumno.id_cateq,
            id_doc=documento.id_doc,
            id_usuario=usuario_actual.id_usuario,
            estado=exp.estado,
            observacion=obs_limpia,
            fecha_rec=func.now() if exp.estado == "Entregado" else None,
            anio_ciclo=alumno.anio_ciclo,
        )
        db.add(registro)
        accion = "registrado"

    db.commit()
    db.refresh(registro)

    return {
        "mensaje": f"Expediente {accion} correctamente",
        "id_exp": registro.id_exp,
        "alumno": f"{alumno.nombres} {alumno.apellidos}",
        "documento": documento.nombre_doc,
        "estado": registro.estado,
        "observacion": registro.observacion,
        "fecha_rec": _a_hora_peru(registro.fecha_rec),
        "tiene_archivo": bool(registro.archivo_key),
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
            models.Expediente.observacion,
            models.Expediente.fecha_rec,
            models.Expediente.archivo_key,
            models.Expediente.archivo_nombre,
            models.Expediente.archivo_mime,
            models.Expediente.archivo_tamano,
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
                "observacion": r.observacion or "",
                "fecha_recepcion": _a_hora_peru(r.fecha_rec),
                "registrado_por": r.registrado_por or "Sistema",
                "tiene_archivo": bool(r.archivo_key),
                "archivo_nombre": r.archivo_nombre,
                "archivo_mime": r.archivo_mime,
                "archivo_tamano": r.archivo_tamano,
            }
            for r in registros
        ],
    }


@router.post(
    "/api/v1/secretaria/expedientes/{id_exp}/archivo",
    response_model=schemas.ExpedienteArchivoResponse,
    tags=["Secretaría"],
)
def subir_archivo_expediente(
    id_exp: int,
    archivo: UploadFile = File(...),
    marcar_entregado: bool = Form(False),
    db: Session = Depends(get_db),
    usuario_actual: models.Usuario = Depends(requerir_modulo("secretaria", "escribir")),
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
                f"Cambia el Año Operativo a {exp.anio_ciclo} para adjuntar o reemplazar archivos."
            ),
        )

    alumno = db.query(models.Catequizando).filter(
        models.Catequizando.id_cateq == exp.id_cateq
    ).first()
    dni_alumno = alumno.dni if alumno else str(exp.id_cateq)

    contenido_raw = archivo.file.read(MAX_ARCHIVO_BYTES + 1)
    contenido, mime_real, ext_real, nombre_limpio = procesar_archivo_adjunto(
        contenido_raw,
        archivo.filename or "documento",
    )
    verificar_cuota_r2(db, len(contenido), bytes_reemplazados=exp.archivo_tamano or 0)

    nueva_key = construir_key_archivo("expedientes", exp.anio_ciclo, dni_alumno, exp.id_exp, ext_real)
    key_anterior = exp.archivo_key

    # 1. Subir primero el nuevo objeto a R2
    subir_objeto_r2(nueva_key, contenido, mime_real)

    # 2. Guardar metadatos en TiDB; si falla la BD, limpiar el objeto recién subido
    try:
        exp.archivo_key = nueva_key
        exp.archivo_nombre = nombre_limpio
        exp.archivo_mime = mime_real
        exp.archivo_tamano = len(contenido)
        exp.id_usuario = usuario_actual.id_usuario
        if marcar_entregado and exp.estado != "Entregado":
            exp.estado = "Entregado"
            exp.observacion = None
            exp.fecha_rec = func.now()
        db.commit()
        db.refresh(exp)
    except Exception:
        db.rollback()
        eliminar_objeto_r2(nueva_key)
        raise

    # 3. Borrar archivo anterior (si existía) para no dejar huérfanos en R2
    if key_anterior and key_anterior != nueva_key:
        eliminar_objeto_r2(key_anterior)

    return schemas.ExpedienteArchivoResponse(
        mensaje="Archivo digital guardado correctamente en almacenamiento privado.",
        id_exp=exp.id_exp,
        estado=exp.estado,
        archivo_nombre=exp.archivo_nombre,
        archivo_mime=exp.archivo_mime,
        archivo_tamano=exp.archivo_tamano,
    )


@router.get(
    "/api/v1/secretaria/expedientes/{id_exp}/archivo-contenido",
    tags=["Secretaría"],
)
def descargar_contenido_archivo_expediente(
    id_exp: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("secretaria", "leer")),
):
    exp = db.query(models.Expediente).filter(models.Expediente.id_exp == id_exp).first()
    if not exp:
        raise HTTPException(status_code=404, detail="Registro de expediente no encontrado.")
    if not exp.archivo_key:
        raise HTTPException(status_code=404, detail="Este expediente no tiene un archivo digital adjunto.")

    contenido, mime_r2 = descargar_objeto_r2(exp.archivo_key)
    nombre_seguro = re.sub(r"[^A-Za-z0-9._-]", "_", exp.archivo_nombre or "documento")
    return Response(
        content=contenido,
        media_type=exp.archivo_mime or mime_r2 or "application/octet-stream",
        headers={
            "Content-Disposition": f'inline; filename="{nombre_seguro}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get(
    "/api/v1/secretaria/expedientes/{id_exp}/archivo-url",
    response_model=schemas.ExpedienteUrlResponse,
    tags=["Secretaría"],
)
def obtener_url_archivo_expediente(
    id_exp: int,
    descargar: bool = False,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("secretaria", "leer")),
):
    exp = db.query(models.Expediente).filter(models.Expediente.id_exp == id_exp).first()
    if not exp:
        raise HTTPException(status_code=404, detail="Registro de expediente no encontrado.")
    if not exp.archivo_key:
        raise HTTPException(status_code=404, detail="Este expediente no tiene un archivo digital adjunto.")

    url, ttl = generar_url_firmada_lectura(
        key=exp.archivo_key,
        nombre_archivo=exp.archivo_nombre,
        content_type=exp.archivo_mime,
        descargar=descargar,
    )
    return schemas.ExpedienteUrlResponse(
        url=url,
        expira_en_seg=ttl,
        archivo_nombre=exp.archivo_nombre or "documento",
        archivo_mime=exp.archivo_mime or "application/octet-stream",
        archivo_tamano=int(exp.archivo_tamano or 0),
    )


@router.delete(
    "/api/v1/secretaria/expedientes/{id_exp}/archivo",
    tags=["Secretaría"],
)
def eliminar_archivo_expediente(
    id_exp: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("secretaria", "eliminar")),
):
    exp = db.query(models.Expediente).filter(models.Expediente.id_exp == id_exp).first()
    if not exp:
        raise HTTPException(status_code=404, detail="Registro de expediente no encontrado.")
    if not exp.archivo_key:
        raise HTTPException(status_code=404, detail="Este expediente no tiene un archivo adjunto.")

    anio_actual = obtener_anio_activo(db)
    if exp.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este expediente pertenece a la promoción {exp.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {exp.anio_ciclo} si necesitas eliminar su archivo."
            ),
        )

    key_anterior = exp.archivo_key
    exp.archivo_key = None
    exp.archivo_nombre = None
    exp.archivo_mime = None
    exp.archivo_tamano = None
    db.commit()

    eliminar_objeto_r2(key_anterior)
    return {"mensaje": "Archivo digital eliminado correctamente."}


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

    key_anterior = exp.archivo_key
    db.delete(exp)
    db.commit()
    eliminar_objeto_r2(key_anterior)
    return {"mensaje": "Registro eliminado correctamente."}