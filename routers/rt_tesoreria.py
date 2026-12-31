import re
from decimal import Decimal, InvalidOperation
from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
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

METODOS_PAGO_MAP = {
    "efectivo": "Efectivo",
    "yape": "Yape",
    "transferencia": "Transferencia",
}


def _normalizar_metodo_pago(raw: str | None) -> str | None:
    return METODOS_PAGO_MAP.get((raw or "").strip().lower())


def _requerir_tesoreria_o_resumen_leer(
    usuario: models.Usuario = Depends(obtener_usuario_actual),
):
    permisos = calcular_permisos_efectivos(usuario)
    if "leer" in permisos.get("tesoreria", []) or "leer" in permisos.get("resumen", []):
        return usuario
    if getattr(usuario, "tmp_expirada", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tu clave temporal expiró o fue revocada. Solicita una nueva o vuelve a iniciar sesión.",
        )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="No tienes permiso de lectura para consultar conceptos de pago.",
    )


@router.get("/api/v1/tesoreria/r2/estado", tags=["Tesorería"])
def estado_almacenamiento_r2_tesoreria(
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("tesoreria", "leer")),
):
    return resumen_estado_r2(db)


@router.get("/tesoreria/balance", tags=["Tesorería"])
def obtener_balance_caja(
    usuario_actual: models.Usuario = Depends(requerir_modulo("tesoreria", "leer")),
):
    return {
        "mensaje": "Acceso concedido a la bóveda de datos financieros",
        "usuario_operador": usuario_actual.nombres,
        "rol_detectado": usuario_actual.id_rol,
    }


@router.post("/api/v1/tesoreria/conceptos", tags=["Tesorería"])
def crear_concepto(
    concepto: schemas.ConceptoPagoCreate,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("tesoreria", "escribir")),
):
    nombre_limpio = (concepto.nombre_conc or "").strip()
    if not nombre_limpio:
        raise HTTPException(status_code=400, detail="Ingresa el nombre del concepto de pago.")
    try:
        monto_dec = Decimal(str(concepto.monto_base))
    except (InvalidOperation, ValueError, TypeError):
        raise HTTPException(status_code=400, detail="El monto base no es válido.")
    if not monto_dec.is_finite() or monto_dec <= 0:
        raise HTTPException(status_code=400, detail="El monto base debe ser mayor a 0.")

    anio_actual = obtener_anio_activo(db)
    existe = db.query(models.ConceptoPago).filter(
        func.lower(models.ConceptoPago.nombre_conc) == nombre_limpio.lower(),
        models.ConceptoPago.anio_ciclo == anio_actual,
    ).first()
    if existe:
        raise HTTPException(status_code=400, detail="Ese concepto de pago ya existe en este año.")

    nuevo = models.ConceptoPago(
        nombre_conc=nombre_limpio,
        monto_base=monto_dec,
        anio_ciclo=anio_actual,
    )
    db.add(nuevo)
    try:
        db.commit()
        db.refresh(nuevo)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Ese concepto de pago ya existe en este año.")

    return {
        "mensaje": "Concepto creado",
        "id_concepto": nuevo.id_concepto,
        "monto_base": float(nuevo.monto_base),
    }


@router.get("/api/v1/tesoreria/conceptos", tags=["Tesorería"])
def listar_conceptos(
    anio: int | None = None,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(_requerir_tesoreria_o_resumen_leer),
):
    anio_obj = anio or obtener_anio_activo(db)
    return db.query(models.ConceptoPago).filter(
        models.ConceptoPago.anio_ciclo == anio_obj
    ).all()


@router.post("/api/v1/tesoreria/pagos", tags=["Tesorería"])
def registrar_pago(
    pago: schemas.PagoCreate,
    db: Session = Depends(get_db),
    usuario_actual: models.Usuario = Depends(requerir_modulo("tesoreria", "escribir")),
):
    codigo_boleta = (pago.codigo_boleta or "").strip().upper()
    if not codigo_boleta:
        raise HTTPException(
            status_code=400,
            detail="Ingresa el código de la boleta física (ej: B001-00452).",
        )

    metodo_final = _normalizar_metodo_pago(pago.metodo_pago)
    if not metodo_final:
        raise HTTPException(
            status_code=400,
            detail="Método de pago inválido. Usa: Efectivo, Yape o Transferencia.",
        )

    anio_actual = obtener_anio_activo(db)
    alumno = db.query(models.Catequizando).filter(
        models.Catequizando.dni == pago.dni_catequizando.strip(),
        models.Catequizando.anio_ciclo == anio_actual,
    ).first()
    if not alumno:
        raise HTTPException(
            status_code=404,
            detail=f"Catequizando no encontrado con ese DNI en la promoción activa ({anio_actual}).",
        )

    concepto = db.query(models.ConceptoPago).filter(
        models.ConceptoPago.id_concepto == pago.id_concepto
    ).first()
    if not concepto:
        raise HTTPException(status_code=404, detail="Concepto de pago no encontrado.")

    if concepto.anio_ciclo != alumno.anio_ciclo:
        raise HTTPException(
            status_code=400,
            detail=(
                f"El concepto '{concepto.nombre_conc}' pertenece a la promoción {concepto.anio_ciclo}, "
                f"no a la promoción {alumno.anio_ciclo} del catequizando."
            ),
        )

    # Sin pagos por cuotas: un concepto solo puede pagarse una vez por catequizando y promoción
    pago_existente = db.query(models.Pago).filter(
        models.Pago.id_cateq == alumno.id_cateq,
        models.Pago.id_concepto == concepto.id_concepto,
        models.Pago.anio_ciclo == alumno.anio_ciclo,
    ).first()
    if pago_existente:
        fecha_prev = _a_hora_peru(pago_existente.fecha_hora)
        boleta_prev = pago_existente.codigo_boleta or "-"
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"{alumno.nombres} {alumno.apellidos} ya tiene pagado '{concepto.nombre_conc}' "
                f"(Boleta: {boleta_prev}, fecha: {fecha_prev})."
            ),
        )

    # Opción A: misma boleta permitida solo para el mismo catequizando (ej: varios conceptos juntos)
    boleta_otro = (
        db.query(
            models.Pago.id_pago,
            models.Catequizando.dni,
            models.Catequizando.nombres,
            models.Catequizando.apellidos,
        )
        .join(models.Catequizando, models.Pago.id_cateq == models.Catequizando.id_cateq)
        .filter(
            models.Pago.anio_ciclo == alumno.anio_ciclo,
            models.Pago.codigo_boleta.is_not(None),
            func.lower(models.Pago.codigo_boleta) == codigo_boleta.lower(),
            models.Pago.id_cateq != alumno.id_cateq,
        )
        .first()
    )
    if boleta_otro:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"La boleta '{codigo_boleta}' ya fue registrada para otro catequizando: "
                f"{boleta_otro.nombres} {boleta_otro.apellidos} (DNI: {boleta_otro.dni})."
            ),
        )

    nuevo_pago = models.Pago(
        id_cateq=alumno.id_cateq,
        id_usuario=usuario_actual.id_usuario,
        id_concepto=concepto.id_concepto,
        monto=concepto.monto_base,
        codigo_boleta=codigo_boleta,
        metodo_pago=metodo_final,
        anio_ciclo=alumno.anio_ciclo,
    )
    db.add(nuevo_pago)
    try:
        db.commit()
        db.refresh(nuevo_pago)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"No se pudo registrar el pago porque '{concepto.nombre_conc}' ya fue cobrado para este catequizando.",
        )

    return {
        "mensaje": "Pago registrado correctamente",
        "id_pago": nuevo_pago.id_pago,
        "alumno": f"{alumno.nombres} {alumno.apellidos}",
        "concepto": concepto.nombre_conc,
        "codigo_boleta": nuevo_pago.codigo_boleta,
        "monto": float(nuevo_pago.monto),
        "metodo_pago": nuevo_pago.metodo_pago,
        "fecha_hora": _a_hora_peru(nuevo_pago.fecha_hora),
        "tiene_archivo": False,
    }


@router.get("/api/v1/tesoreria/pagos", tags=["Tesorería"])
def listar_pagos(
    anio: int | None = None,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("tesoreria", "leer")),
):
    anio_obj = anio or obtener_anio_activo(db)

    registros = (
        db.query(
            models.Pago.id_pago,
            models.Catequizando.dni,
            models.Catequizando.nombres,
            models.Catequizando.apellidos,
            models.Catequizando.colegio,
            models.Catequizando.grupo,
            models.ConceptoPago.nombre_conc,
            models.Pago.codigo_boleta,
            models.Pago.monto,
            models.Pago.metodo_pago,
            models.Pago.fecha_hora,
            models.Pago.archivo_key,
            models.Pago.archivo_nombre,
            models.Pago.archivo_mime,
            models.Pago.archivo_tamano,
            models.Usuario.nombres.label("registrado_por"),
        )
        .join(models.Catequizando, models.Pago.id_cateq == models.Catequizando.id_cateq)
        .join(models.ConceptoPago, models.Pago.id_concepto == models.ConceptoPago.id_concepto)
        .outerjoin(models.Usuario, models.Pago.id_usuario == models.Usuario.id_usuario)
        .filter(models.Pago.anio_ciclo == anio_obj)
        .order_by(models.Pago.fecha_hora.desc())
        .all()
    )

    total = sum((Decimal(str(r.monto)) for r in registros if r.monto is not None), Decimal("0"))

    return {
        "total_recaudado": float(total),
        "cantidad_pagos": len(registros),
        "pagos": [
            {
                "id_pago": r.id_pago,
                "dni": r.dni,
                "alumno": f"{r.nombres} {r.apellidos}",
                "colegio": r.colegio or "Sin asignar",
                "grupo": r.grupo or "Sin asignar",
                "concepto": r.nombre_conc,
                "codigo_boleta": r.codigo_boleta or "-",
                "monto": float(r.monto),
                "metodo_pago": r.metodo_pago,
                "fecha_hora": _a_hora_peru(r.fecha_hora),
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
    "/api/v1/tesoreria/pagos/{id_pago}/archivo",
    response_model=schemas.ArchivoAdjuntoResponse,
    tags=["Tesorería"],
)
def subir_comprobante_pago(
    id_pago: int,
    archivo: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("tesoreria", "escribir")),
):
    pago = db.query(models.Pago).filter(models.Pago.id_pago == id_pago).first()
    if not pago:
        raise HTTPException(status_code=404, detail="Pago no encontrado.")

    anio_actual = obtener_anio_activo(db)
    if pago.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este pago pertenece a la promoción {pago.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {pago.anio_ciclo} para adjuntar o reemplazar su comprobante."
            ),
        )

    alumno = db.query(models.Catequizando).filter(
        models.Catequizando.id_cateq == pago.id_cateq
    ).first()
    dni_alumno = alumno.dni if alumno else str(pago.id_cateq)

    contenido_raw = archivo.file.read(MAX_ARCHIVO_BYTES + 1)
    contenido, mime_real, ext_real, nombre_limpio = procesar_archivo_adjunto(
        contenido_raw,
        archivo.filename or "comprobante",
    )
    verificar_cuota_r2(db, len(contenido), bytes_reemplazados=pago.archivo_tamano or 0)

    nueva_key = construir_key_archivo("pagos", pago.anio_ciclo, dni_alumno, pago.id_pago, ext_real)
    key_anterior = pago.archivo_key

    subir_objeto_r2(nueva_key, contenido, mime_real)

    try:
        pago.archivo_key = nueva_key
        pago.archivo_nombre = nombre_limpio
        pago.archivo_mime = mime_real
        pago.archivo_tamano = len(contenido)
        # Conserva pago.id_usuario original para mantener auditoría de quién cobró el dinero
        db.commit()
        db.refresh(pago)
    except Exception:
        db.rollback()
        eliminar_objeto_r2(nueva_key)
        raise

    if key_anterior and key_anterior != nueva_key:
        eliminar_objeto_r2(key_anterior)

    return schemas.ArchivoAdjuntoResponse(
        mensaje="Comprobante guardado correctamente en almacenamiento privado.",
        id_registro=pago.id_pago,
        archivo_nombre=pago.archivo_nombre,
        archivo_mime=pago.archivo_mime,
        archivo_tamano=pago.archivo_tamano,
    )


@router.get(
    "/api/v1/tesoreria/pagos/{id_pago}/archivo-contenido",
    tags=["Tesorería"],
)
def descargar_contenido_comprobante_pago(
    id_pago: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("tesoreria", "leer")),
):
    pago = db.query(models.Pago).filter(models.Pago.id_pago == id_pago).first()
    if not pago:
        raise HTTPException(status_code=404, detail="Pago no encontrado.")
    if not pago.archivo_key:
        raise HTTPException(status_code=404, detail="Este pago no tiene un comprobante adjunto.")

    contenido, mime_r2 = descargar_objeto_r2(pago.archivo_key)
    nombre_seguro = re.sub(r"[^A-Za-z0-9._-]", "_", pago.archivo_nombre or "comprobante")
    return Response(
        content=contenido,
        media_type=pago.archivo_mime or mime_r2 or "application/octet-stream",
        headers={
            "Content-Disposition": f'inline; filename="{nombre_seguro}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get(
    "/api/v1/tesoreria/pagos/{id_pago}/archivo-url",
    response_model=schemas.ArchivoUrlResponse,
    tags=["Tesorería"],
)
def obtener_url_comprobante_pago(
    id_pago: int,
    descargar: bool = False,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("tesoreria", "leer")),
):
    pago = db.query(models.Pago).filter(models.Pago.id_pago == id_pago).first()
    if not pago:
        raise HTTPException(status_code=404, detail="Pago no encontrado.")
    if not pago.archivo_key:
        raise HTTPException(status_code=404, detail="Este pago no tiene un comprobante adjunto.")

    url, ttl = generar_url_firmada_lectura(
        key=pago.archivo_key,
        nombre_archivo=pago.archivo_nombre,
        content_type=pago.archivo_mime,
        descargar=descargar,
    )
    return schemas.ArchivoUrlResponse(
        url=url,
        expira_en_seg=ttl,
        archivo_nombre=pago.archivo_nombre or "comprobante",
        archivo_mime=pago.archivo_mime or "application/octet-stream",
        archivo_tamano=int(pago.archivo_tamano or 0),
    )


@router.delete("/api/v1/tesoreria/pagos/{id_pago}/archivo", tags=["Tesorería"])
def eliminar_comprobante_pago(
    id_pago: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("tesoreria", "eliminar")),
):
    pago = db.query(models.Pago).filter(models.Pago.id_pago == id_pago).first()
    if not pago:
        raise HTTPException(status_code=404, detail="Pago no encontrado.")
    if not pago.archivo_key:
        raise HTTPException(status_code=404, detail="Este pago no tiene un comprobante adjunto.")

    anio_actual = obtener_anio_activo(db)
    if pago.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este pago pertenece a la promoción {pago.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {pago.anio_ciclo} si necesitas eliminar su comprobante."
            ),
        )

    key_anterior = pago.archivo_key
    pago.archivo_key = None
    pago.archivo_nombre = None
    pago.archivo_mime = None
    pago.archivo_tamano = None
    db.commit()

    eliminar_objeto_r2(key_anterior)
    return {"mensaje": "Comprobante eliminado correctamente."}


@router.delete("/api/v1/tesoreria/pagos/{id_pago}", tags=["Tesorería"])
def eliminar_pago(
    id_pago: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("tesoreria", "eliminar")),
):
    pago = db.query(models.Pago).filter(models.Pago.id_pago == id_pago).first()
    if not pago:
        raise HTTPException(status_code=404, detail="Pago no encontrado.")

    anio_actual = obtener_anio_activo(db)
    if pago.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este pago pertenece a la promoción {pago.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {pago.anio_ciclo} si necesitas anularlo."
            ),
        )

    key_anterior = pago.archivo_key
    db.delete(pago)
    db.commit()
    eliminar_objeto_r2(key_anterior)
    return {"mensaje": "Pago anulado y eliminado correctamente."}