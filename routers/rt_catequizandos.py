from typing import List
from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel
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
    requerir_solo_admin,
)
from utils_r2 import (
    MAX_ARCHIVO_BYTES,
    construir_key_archivo,
    descargar_objeto_r2,
    eliminar_objeto_r2,
    procesar_foto_perfil,
    subir_objeto_r2,
    verificar_cuota_r2,
)

router = APIRouter()

MODULOS_LECTURA_PADRON = {"directorio", "visualizador", "tesoreria", "secretaria", "grupos"}
# 1 subida inicial + 1 cambio permitido desde la APK de catequizandos
MAX_SUBIDAS_FOTO_APP = 2


class FotoBloqueoUpdate(BaseModel):
    bloqueada: bool


class FotoAutorizarUpdate(BaseModel):
    reiniciar: bool = False


def _requerir_lectura_padron(
    usuario: models.Usuario = Depends(obtener_usuario_actual),
):
    permisos = calcular_permisos_efectivos(usuario)
    if any("leer" in permisos.get(mod, []) for mod in MODULOS_LECTURA_PADRON):
        return usuario
    if getattr(usuario, "tmp_expirada", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tu clave temporal expiró o fue revocada. Solicita una nueva o vuelve a iniciar sesión.",
        )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="No tienes permiso para consultar el padrón de catequizandos.",
    )


def _construir_ficha_completa(
    alumno: models.Catequizando,
    db: Session,
    *,
    incluir_pagos: bool = True,
    incluir_documentos: bool = True,
) -> dict:
    id_cateq = alumno.id_cateq

    asistencias_db = (
        db.query(
            models.Asistencia.tipo_asistencia,
            models.Asistencia.detalle_evento,
            models.Asistencia.estado,
            models.Asistencia.metodo_registro,
            models.Asistencia.fecha_hora,
            models.Usuario.nombres.label("registrado_por"),
        )
        .outerjoin(models.Usuario, models.Asistencia.id_usuario == models.Usuario.id_usuario)
        .filter(models.Asistencia.id_cateq == id_cateq)
        .order_by(models.Asistencia.fecha_hora.asc())
        .all()
    )

    asistencias_lista = [
        {
            "tipo": a.tipo_asistencia,
            "detalle": a.detalle_evento or "-",
            "estado": a.estado or "Presente",
            "metodo": a.metodo_registro or "QR",
            "fecha_hora": _a_hora_peru(a.fecha_hora),
            "registrado_por": a.registrado_por or "Sistema",
        }
        for a in asistencias_db
    ]

    resumen_pagos = []
    historial_pagos = []
    if incluir_pagos:
        conceptos = db.query(models.ConceptoPago).filter(
            models.ConceptoPago.anio_ciclo == alumno.anio_ciclo
        ).all()
        pagos_db = (
            db.query(
                models.Pago.id_pago,
                models.Pago.id_concepto,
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
            .join(models.ConceptoPago, models.Pago.id_concepto == models.ConceptoPago.id_concepto)
            .outerjoin(models.Usuario, models.Pago.id_usuario == models.Usuario.id_usuario)
            .filter(models.Pago.id_cateq == id_cateq)
            .order_by(models.Pago.fecha_hora.desc())
            .all()
        )

        pagos_por_concepto = {}
        for p in pagos_db:
            pagos_por_concepto[p.id_concepto] = pagos_por_concepto.get(p.id_concepto, 0.0) + float(p.monto)

        for c in conceptos:
            base = float(c.monto_base)
            pagado = pagos_por_concepto.get(c.id_concepto, 0.0)
            debe = max(0.0, round(base - pagado, 2))
            estado_p = "Pagado" if debe == 0 else "Pendiente"
            resumen_pagos.append({
                "Concepto": c.nombre_conc,
                "Monto Base (S/)": base,
                "Pagado (S/)": pagado,
                "Debe (S/)": debe,
                "Estado": estado_p,
            })

        historial_pagos = [
            {
                "ID": p.id_pago,
                "Concepto": p.nombre_conc,
                "Boleta": p.codigo_boleta or "-",
                "Monto (S/)": float(p.monto),
                "Método": p.metodo_pago,
                "Fecha y Hora": _a_hora_peru(p.fecha_hora),
                "Registrado por": p.registrado_por or "Sistema",
                "tiene_archivo": bool(p.archivo_key),
                "archivo_nombre": p.archivo_nombre,
                "archivo_mime": p.archivo_mime,
                "archivo_tamano": p.archivo_tamano,
            }
            for p in pagos_db
        ]

    documentos_lista = []
    if incluir_documentos:
        docs_catalogo = db.query(models.DocumentoRequisito).all()
        exp_db = (
            db.query(
                models.Expediente.id_exp,
                models.Expediente.id_doc,
                models.Expediente.estado,
                models.Expediente.observacion,
                models.Expediente.fecha_rec,
                models.Expediente.archivo_key,
                models.Expediente.archivo_nombre,
                models.Expediente.archivo_mime,
                models.Expediente.archivo_tamano,
                models.Usuario.nombres.label("registrado_por"),
            )
            .outerjoin(models.Usuario, models.Expediente.id_usuario == models.Usuario.id_usuario)
            .filter(models.Expediente.id_cateq == id_cateq)
            .all()
        )
        mapa_exp = {e.id_doc: e for e in exp_db}

        for d in docs_catalogo:
            reg = mapa_exp.get(d.id_doc)
            documentos_lista.append({
                "id_exp": reg.id_exp if reg else None,
                "Documento": d.nombre_doc,
                "Obligatorio": "Sí" if d.es_obligatorio else "No",
                "Estado": reg.estado if reg else "Sin entregar",
                "Observación": (reg.observacion or "-") if (reg and reg.estado == "Observado") else "-",
                "Fecha Recepción": _a_hora_peru(reg.fecha_rec) if (reg and reg.fecha_rec) else "-",
                "Registrado por": (reg.registrado_por or "Sistema") if reg else "-",
                "tiene_archivo": bool(reg and reg.archivo_key),
                "archivo_nombre": reg.archivo_nombre if reg else None,
                "archivo_mime": reg.archivo_mime if reg else None,
                "archivo_tamano": reg.archivo_tamano if reg else None,
            })

    cambios_app = int(alumno.foto_cambios_app or 0)
    return {
        "datos": {
            "ID": alumno.id_cateq,
            "DNI": alumno.dni,
            "Nombres": alumno.nombres,
            "Apellidos": alumno.apellidos,
            "QR Token": alumno.qr_token,
            "Colegio": alumno.colegio or "Sin asignar",
            "Grupo": alumno.grupo or "Sin asignar",
            "Salón": alumno.salon or "Sin asignar",
            "Bautismo": alumno.estado_bautismo or "Bautizado",
            "Celular Joven": alumno.celular_joven or "-",
            "Apoderado 1": f"{alumno.celular_apoderado_1} ({alumno.parentesco_apoderado_1 or 'Apoderado'})" if alumno.celular_apoderado_1 else "-",
            "Apoderado 2": f"{alumno.celular_apoderado_2} ({alumno.parentesco_apoderado_2 or 'Apoderado'})" if alumno.celular_apoderado_2 else "-",
            "tiene_pin": bool(alumno.pin_hash),
            "tiene_foto": bool(alumno.foto_key),
            "foto_bloqueada": bool(alumno.foto_bloqueada),
            "foto_tamano": int(alumno.foto_tamano or 0) if alumno.foto_key else None,
            "foto_cambios_app": cambios_app,
            "foto_cambios_max": MAX_SUBIDAS_FOTO_APP,
            "foto_cambios_restantes": max(0, MAX_SUBIDAS_FOTO_APP - cambios_app),
        },
        "asistencias": asistencias_lista,
        "pagos": {
            "resumen": resumen_pagos,
            "historial": historial_pagos,
        },
        "documentos": documentos_lista,
    }


@router.post("/api/v1/catequizandos", tags=["Gestión de Catequizandos"])
def crear_catequizando(
    datos: schemas.CatequizandoCreate,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("directorio", "escribir")),
):
    dni_limpio = (datos.dni or "").strip()
    nombres_limpio = (datos.nombres or "").strip()
    apellidos_limpio = (datos.apellidos or "").strip()

    if len(dni_limpio) != 8 or not dni_limpio.isdigit():
        raise HTTPException(status_code=400, detail="El DNI debe tener exactamente 8 dígitos numéricos.")
    if not nombres_limpio or not apellidos_limpio:
        raise HTTPException(status_code=400, detail="Completa los nombres y apellidos del catequizando.")

    anio_actual = obtener_anio_activo(db)
    existe = db.query(models.Catequizando).filter(
        models.Catequizando.dni == dni_limpio,
        models.Catequizando.anio_ciclo == anio_actual,
    ).first()
    if existe:
        raise HTTPException(status_code=400, detail="Ya existe un catequizando con ese DNI en este año.")

    qr_generado = f"CAT-{dni_limpio}"
    nuevo = models.Catequizando(
        dni=dni_limpio,
        nombres=nombres_limpio,
        apellidos=apellidos_limpio,
        qr_token=qr_generado,
        colegio=datos.colegio,
        estado_bautismo=datos.estado_bautismo or "Bautizado",
        celular_joven=datos.celular_joven,
        celular_apoderado_1=datos.celular_apoderado_1,
        parentesco_apoderado_1=datos.parentesco_apoderado_1,
        celular_apoderado_2=datos.celular_apoderado_2,
        parentesco_apoderado_2=datos.parentesco_apoderado_2,
        anio_ciclo=anio_actual,
    )
    db.add(nuevo)
    db.commit()
    db.refresh(nuevo)

    return {
        "mensaje": "Catequizando registrado exitosamente",
        "id": nuevo.id_cateq,
        "qr_token": nuevo.qr_token,
    }


@router.get("/api/v1/catequizandos", tags=["Gestión de Catequizandos"])
def listar_catequizandos(
    anio: int | None = None,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(_requerir_lectura_padron),
):
    anio_obj = anio or obtener_anio_activo(db)

    jovenes = db.query(models.Catequizando).filter(
        models.Catequizando.anio_ciclo == anio_obj
    ).all()

    asis_agg = (
        db.query(
            models.Asistencia.id_cateq,
            models.Asistencia.tipo_asistencia,
            func.count(models.Asistencia.id_asis),
        )
        .filter(models.Asistencia.anio_ciclo == anio_obj)
        .group_by(models.Asistencia.id_cateq, models.Asistencia.tipo_asistencia)
        .all()
    )
    mapa_asis = {(r[0], r[1]): int(r[2] or 0) for r in asis_agg}

    resultado = []
    for j in jovenes:
        cat = mapa_asis.get((j.id_cateq, "Catequesis"), 0)
        misas = mapa_asis.get((j.id_cateq, "Misa"), 0)
        acts = mapa_asis.get((j.id_cateq, "Actividad Parroquial"), 0)
        cambios_app = int(j.foto_cambios_app or 0)

        resultado.append({
            "ID": j.id_cateq,
            "DNI": j.dni,
            "Nombres": j.nombres,
            "Apellidos": j.apellidos,
            "QR Token": j.qr_token,
            "Colegio": j.colegio or "Sin asignar",
            "Grupo": j.grupo or "Sin asignar",
            "Salón": j.salon or "Sin asignar",
            "Bautismo": j.estado_bautismo or "Bautizado",
            "Celular Joven": j.celular_joven or "-",
            "Apoderado 1": f"{j.celular_apoderado_1} ({j.parentesco_apoderado_1 or 'Apoderado'})" if j.celular_apoderado_1 else "-",
            "Apoderado 2": f"{j.celular_apoderado_2} ({j.parentesco_apoderado_2 or 'Apoderado'})" if j.celular_apoderado_2 else "-",
            "Catequesis": cat,
            "Misas": misas,
            "Actividades": acts,
            "celular_joven_raw": j.celular_joven or "",
            "celular_apoderado_1_raw": j.celular_apoderado_1 or "",
            "parentesco_apoderado_1_raw": j.parentesco_apoderado_1 or "",
            "celular_apoderado_2_raw": j.celular_apoderado_2 or "",
            "parentesco_apoderado_2_raw": j.parentesco_apoderado_2 or "",
            "tiene_pin_raw": bool(j.pin_hash),
            "tiene_foto_raw": bool(j.foto_key),
            "foto_bloqueada_raw": bool(j.foto_bloqueada),
            "foto_tamano_raw": int(j.foto_tamano or 0) if j.foto_key else 0,
            "foto_cambios_app_raw": cambios_app,
            "foto_cambios_max_raw": MAX_SUBIDAS_FOTO_APP,
            "foto_cambios_restantes_raw": max(0, MAX_SUBIDAS_FOTO_APP - cambios_app),
        })
    return resultado


@router.put("/api/v1/catequizandos/{id_cateq}", tags=["Gestión de Catequizandos"])
def editar_catequizando(
    id_cateq: int,
    datos: schemas.CatequizandoUpdate,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("directorio", "escribir")),
):
    alumno = db.query(models.Catequizando).filter(models.Catequizando.id_cateq == id_cateq).first()
    if not alumno:
        raise HTTPException(status_code=404, detail="Catequizando no encontrado.")

    anio_actual = obtener_anio_activo(db)
    if alumno.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este catequizando pertenece a la promoción {alumno.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {alumno.anio_ciclo} si necesitas editarlo."
            ),
        )

    dni_limpio = (datos.dni or "").strip()
    nombres_limpio = (datos.nombres or "").strip()
    apellidos_limpio = (datos.apellidos or "").strip()

    if len(dni_limpio) != 8 or not dni_limpio.isdigit():
        raise HTTPException(status_code=400, detail="El DNI debe tener exactamente 8 dígitos numéricos.")
    if not nombres_limpio or not apellidos_limpio:
        raise HTTPException(status_code=400, detail="Completa los nombres y apellidos del catequizando.")

    duplicado = db.query(models.Catequizando).filter(
        models.Catequizando.dni == dni_limpio,
        models.Catequizando.anio_ciclo == alumno.anio_ciclo,
        models.Catequizando.id_cateq != id_cateq,
    ).first()
    if duplicado:
        raise HTTPException(status_code=400, detail="Ese DNI ya pertenece a otro catequizando en este año.")

    alumno.dni = dni_limpio
    alumno.nombres = nombres_limpio
    alumno.apellidos = apellidos_limpio
    alumno.qr_token = f"CAT-{dni_limpio}"
    alumno.colegio = datos.colegio
    alumno.estado_bautismo = datos.estado_bautismo or "Bautizado"
    alumno.celular_joven = datos.celular_joven
    alumno.celular_apoderado_1 = datos.celular_apoderado_1
    alumno.parentesco_apoderado_1 = datos.parentesco_apoderado_1
    alumno.celular_apoderado_2 = datos.celular_apoderado_2
    alumno.parentesco_apoderado_2 = datos.parentesco_apoderado_2

    db.commit()
    db.refresh(alumno)
    return {"mensaje": "Catequizando actualizado correctamente", "qr_token": alumno.qr_token}


@router.delete("/api/v1/catequizandos/{id_cateq}", tags=["Gestión de Catequizandos"])
def eliminar_catequizando(
    id_cateq: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("directorio", "eliminar")),
):
    alumno = db.query(models.Catequizando).filter(models.Catequizando.id_cateq == id_cateq).first()
    if not alumno:
        raise HTTPException(status_code=404, detail="Catequizando no encontrado.")

    anio_actual = obtener_anio_activo(db)
    if alumno.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este catequizando pertenece a la promoción {alumno.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {alumno.anio_ciclo} si necesitas eliminarlo."
            ),
        )

    # Guardamos las claves R2 de sus expedientes y foto de perfil antes de borrar en cascada
    keys_r2_expedientes = [
        fila[0]
        for fila in db.query(models.Expediente.archivo_key)
        .filter(
            models.Expediente.id_cateq == id_cateq,
            models.Expediente.archivo_key.isnot(None),
        )
        .all()
    ]
    key_foto_perfil = alumno.foto_key

    try:
        db.delete(alumno)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail="No se puede eliminar porque tiene pagos registrados. Anula sus pagos primero.",
        )

    for key_exp in keys_r2_expedientes:
        eliminar_objeto_r2(key_exp)
    if key_foto_perfil:
        eliminar_objeto_r2(key_foto_perfil)

    return {"mensaje": "Catequizando eliminado correctamente."}


@router.get("/api/v1/catequizandos/{id_cateq}/ficha-completa", tags=["Gestión de Catequizandos"])
def obtener_ficha_completa(
    id_cateq: int,
    db: Session = Depends(get_db),
    usuario_actual: models.Usuario = Depends(requerir_modulo("visualizador", "leer")),
):
    alumno = db.query(models.Catequizando).filter(models.Catequizando.id_cateq == id_cateq).first()
    if not alumno:
        raise HTTPException(status_code=404, detail="Catequizando no encontrado.")

    permisos = calcular_permisos_efectivos(usuario_actual)
    ver_tesoreria = "leer" in permisos.get("tesoreria", [])
    ver_secretaria = "leer" in permisos.get("secretaria", [])
    return _construir_ficha_completa(
        alumno,
        db,
        incluir_pagos=ver_tesoreria,
        incluir_documentos=ver_secretaria,
    )


@router.post("/api/v1/catequizandos/{id_cateq}/resetear-pin", tags=["Gestión de Catequizandos"])
def resetear_pin_portal_catequizando(
    id_cateq: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("directorio", "escribir")),
):
    alumno = db.query(models.Catequizando).filter(models.Catequizando.id_cateq == id_cateq).first()
    if not alumno:
        raise HTTPException(status_code=404, detail="Catequizando no encontrado.")

    anio_actual = obtener_anio_activo(db)
    if alumno.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este catequizando pertenece a la promoción {alumno.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {alumno.anio_ciclo} para resetear su PIN."
            ),
        )

    alumno.pin_hash = None
    db.commit()
    return {
        "mensaje": (
            f"PIN del portal reseteado para {alumno.nombres} {alumno.apellidos}. "
            "Ya puede activar uno nuevo usando los últimos 4 dígitos del celular de su apoderado."
        ),
    }


@router.get("/api/v1/catequizandos/{id_cateq}/foto", tags=["Gestión de Catequizandos"])
def ver_foto_catequizando(
    id_cateq: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(_requerir_lectura_padron),
):
    alumno = db.query(models.Catequizando).filter(models.Catequizando.id_cateq == id_cateq).first()
    if not alumno:
        raise HTTPException(status_code=404, detail="Catequizando no encontrado.")
    if not alumno.foto_key:
        raise HTTPException(status_code=404, detail="Este catequizando no tiene foto de perfil.")

    contenido, mime_r2 = descargar_objeto_r2(alumno.foto_key)
    return Response(
        content=contenido,
        media_type=alumno.foto_mime or mime_r2 or "image/jpeg",
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/api/v1/catequizandos/{id_cateq}/foto", tags=["Gestión de Catequizandos"])
def subir_foto_catequizando_staff(
    id_cateq: int,
    archivo: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("directorio", "escribir")),
):
    alumno = db.query(models.Catequizando).filter(models.Catequizando.id_cateq == id_cateq).first()
    if not alumno:
        raise HTTPException(status_code=404, detail="Catequizando no encontrado.")

    anio_actual = obtener_anio_activo(db)
    if alumno.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este catequizando pertenece a la promoción {alumno.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {alumno.anio_ciclo} para actualizar su foto."
            ),
        )

    contenido_raw = archivo.file.read(MAX_ARCHIVO_BYTES + 1)
    contenido, mime_real, ext_real, nombre_limpio = procesar_foto_perfil(
        contenido_raw,
        archivo.filename or "perfil.jpg",
    )
    verificar_cuota_r2(db, len(contenido), bytes_reemplazados=alumno.foto_tamano or 0)

    nueva_key = construir_key_archivo("perfiles", alumno.anio_ciclo, alumno.dni, alumno.id_cateq, ext_real)
    key_anterior = alumno.foto_key

    subir_objeto_r2(nueva_key, contenido, mime_real)
    try:
        alumno.foto_key = nueva_key
        alumno.foto_nombre = nombre_limpio
        alumno.foto_mime = mime_real
        alumno.foto_tamano = len(contenido)
        # La oficina no consume el cupo de cambios del catequizando en la app
        db.commit()
        db.refresh(alumno)
    except Exception:
        db.rollback()
        eliminar_objeto_r2(nueva_key)
        raise

    if key_anterior and key_anterior != nueva_key:
        eliminar_objeto_r2(key_anterior)

    return {
        "mensaje": "Foto de perfil actualizada correctamente.",
        "tiene_foto": True,
        "foto_tamano": alumno.foto_tamano,
    }


@router.delete("/api/v1/catequizandos/{id_cateq}/foto", tags=["Gestión de Catequizandos"])
def eliminar_foto_catequizando_staff(
    id_cateq: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("directorio", "escribir")),
):
    alumno = db.query(models.Catequizando).filter(models.Catequizando.id_cateq == id_cateq).first()
    if not alumno:
        raise HTTPException(status_code=404, detail="Catequizando no encontrado.")

    anio_actual = obtener_anio_activo(db)
    if alumno.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este catequizando pertenece a la promoción {alumno.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {alumno.anio_ciclo} para eliminar su foto."
            ),
        )

    if not alumno.foto_key:
        raise HTTPException(status_code=404, detail="Este catequizando no tiene foto de perfil.")

    key_anterior = alumno.foto_key
    alumno.foto_key = None
    alumno.foto_nombre = None
    alumno.foto_mime = None
    alumno.foto_tamano = None
    db.commit()
    eliminar_objeto_r2(key_anterior)
    return {"mensaje": "Foto de perfil eliminada correctamente."}


@router.put("/api/v1/catequizandos/{id_cateq}/foto-bloqueo", tags=["Gestión de Catequizandos"])
def actualizar_bloqueo_foto_catequizando(
    id_cateq: int,
    datos: FotoBloqueoUpdate,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("directorio", "escribir")),
):
    alumno = db.query(models.Catequizando).filter(models.Catequizando.id_cateq == id_cateq).first()
    if not alumno:
        raise HTTPException(status_code=404, detail="Catequizando no encontrado.")

    anio_actual = obtener_anio_activo(db)
    if alumno.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este catequizando pertenece a la promoción {alumno.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {alumno.anio_ciclo} para modificar este permiso."
            ),
        )

    alumno.foto_bloqueada = bool(datos.bloqueada)
    db.commit()
    estado_txt = "bloqueada" if alumno.foto_bloqueada else "habilitada"
    return {
        "mensaje": f"La subida de foto desde la app quedó {estado_txt}.",
        "foto_bloqueada": alumno.foto_bloqueada,
    }


@router.post("/api/v1/catequizandos/{id_cateq}/foto-autorizar", tags=["Gestión de Catequizandos"])
def autorizar_cambio_foto_catequizando(
    id_cateq: int,
    datos: FotoAutorizarUpdate,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("directorio", "escribir")),
):
    alumno = db.query(models.Catequizando).filter(models.Catequizando.id_cateq == id_cateq).first()
    if not alumno:
        raise HTTPException(status_code=404, detail="Catequizando no encontrado.")

    anio_actual = obtener_anio_activo(db)
    if alumno.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Este catequizando pertenece a la promoción {alumno.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {alumno.anio_ciclo} para autorizar cambios de foto."
            ),
        )

    actual = int(alumno.foto_cambios_app or 0)
    if datos.reiniciar:
        alumno.foto_cambios_app = 0
        alumno.foto_bloqueada = False
        msg = (
            f"Contador reiniciado (0/{MAX_SUBIDAS_FOTO_APP}) y subida habilitada para "
            f"{alumno.nombres} {alumno.apellidos}."
        )
    else:
        # Autoriza 1 cambio adicional desde la app (y desbloquea si estaba bloqueado)
        alumno.foto_cambios_app = max(0, min(actual - 1, MAX_SUBIDAS_FOTO_APP - 1))
        alumno.foto_bloqueada = False
        restantes = MAX_SUBIDAS_FOTO_APP - alumno.foto_cambios_app
        msg = (
            f"Cambio autorizado para {alumno.nombres} {alumno.apellidos}. "
            f"Ahora tiene {restantes} subida(s) disponible(s) desde la app ({alumno.foto_cambios_app}/{MAX_SUBIDAS_FOTO_APP})."
        )

    db.commit()
    db.refresh(alumno)
    return {
        "mensaje": msg,
        "foto_bloqueada": bool(alumno.foto_bloqueada),
        "foto_cambios_app": int(alumno.foto_cambios_app or 0),
        "foto_cambios_max": MAX_SUBIDAS_FOTO_APP,
        "foto_cambios_restantes": max(0, MAX_SUBIDAS_FOTO_APP - int(alumno.foto_cambios_app or 0)),
    }


@router.put("/api/v1/admin/catequizandos/asignar-masivo", tags=["Gestión de Catequizandos"])
def asignar_grupos_y_salones_masivo(
    items: List[schemas.AsignacionMasivaItem],
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("grupos", "escribir")),
):
    anio_actual = obtener_anio_activo(db)
    actualizados = 0
    omitidos_historicos = 0
    for item in items:
        alumno = db.query(models.Catequizando).filter(
            models.Catequizando.id_cateq == item.id_cateq
        ).first()
        if not alumno:
            continue
        if alumno.anio_ciclo != anio_actual:
            omitidos_historicos += 1
            continue
        if item.grupo is not None:
            alumno.grupo = item.grupo if item.grupo != "Sin asignar" else None
        if item.salon is not None:
            alumno.salon = item.salon if item.salon != "Sin asignar" else None
        actualizados += 1
    db.commit()
    sufijo = (
        f" ({omitidos_historicos} omitidos por pertenecer a años históricos.)"
        if omitidos_historicos
        else ""
    )
    return {
        "mensaje": f"Se actualizaron {actualizados} catequizandos correctamente.{sufijo}",
        "actualizados": actualizados,
        "omitidos_historicos": omitidos_historicos,
    }


@router.post("/api/v1/admin/importar/catequizandos", tags=["Gestión de Catequizandos"])
def importar_catequizandos_masivo(
    lista: List[schemas.CatequizandoCreate],
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_solo_admin),
):
    anio_actual = obtener_anio_activo(db)
    creados = 0
    omitidos = 0
    dnis_lote: set[str] = set()

    for item in lista:
        dni_limpio = (item.dni or "").strip()
        nombres_limpio = (item.nombres or "").strip()
        apellidos_limpio = (item.apellidos or "").strip()

        if len(dni_limpio) != 8 or not dni_limpio.isdigit() or not nombres_limpio or not apellidos_limpio:
            omitidos += 1
            continue
        if dni_limpio in dnis_lote:
            omitidos += 1
            continue

        existe = db.query(models.Catequizando).filter(
            models.Catequizando.dni == dni_limpio,
            models.Catequizando.anio_ciclo == anio_actual,
        ).first()
        if existe:
            omitidos += 1
            continue

        nuevo = models.Catequizando(
            dni=dni_limpio,
            nombres=nombres_limpio,
            apellidos=apellidos_limpio,
            qr_token=f"CAT-{dni_limpio}",
            colegio=(item.colegio or "").strip() or None,
            estado_bautismo=(item.estado_bautismo or "").strip() or "Bautizado",
            celular_joven=(item.celular_joven or "").strip() or None,
            celular_apoderado_1=(item.celular_apoderado_1 or "").strip() or None,
            parentesco_apoderado_1=(item.parentesco_apoderado_1 or "").strip() or None,
            celular_apoderado_2=(item.celular_apoderado_2 or "").strip() or None,
            parentesco_apoderado_2=(item.parentesco_apoderado_2 or "").strip() or None,
            grupo=(item.grupo or "").strip() or None,
            salon=(item.salon or "").strip() or None,
            anio_ciclo=anio_actual,
        )
        db.add(nuevo)
        dnis_lote.add(dni_limpio)
        creados += 1

    db.commit()
    return {"mensaje": "Importación finalizada", "creados": creados, "omitidos": omitidos}