import secrets
from datetime import datetime, timedelta, timezone
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session
import models
import schemas
import security
from database import get_db
from routers.rt_deps import (
    PERU_TZ,
    ROLES_ADMIN,
    ROLES_OFICIALES,
    _a_hora_peru,
    calcular_permisos_efectivos,
    normalizar_rol,
    obtener_anio_activo,
    obtener_usuario_actual,
    requerir_admin,
    requerir_modulo,
)

router = APIRouter()


def _requerir_asistencias_o_resumen_leer(
    usuario: models.Usuario = Depends(obtener_usuario_actual),
):
    permisos = calcular_permisos_efectivos(usuario)
    if "leer" in permisos.get("asistencias", []) or "leer" in permisos.get("resumen", []):
        return usuario
    if getattr(usuario, "tmp_expirada", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tu clave temporal expiró o fue revocada. Solicita una nueva o vuelve a iniciar sesión.",
        )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="No tienes permiso de lectura para consultar asistencias.",
    )


def _es_usuario_admin(usuario: models.Usuario) -> bool:
    rol_norm = normalizar_rol(usuario.rol.nombre_rol if usuario.rol else "")
    return rol_norm in ROLES_ADMIN


def _parsear_fecha_cliente(raw: str | None) -> datetime:
    if not raw:
        return datetime.utcnow()
    try:
        dt_cli = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt_cli.tzinfo is not None:
            return dt_cli.astimezone(timezone.utc).replace(tzinfo=None)
        return dt_cli
    except Exception:
        return datetime.utcnow()


def _rango_dia_peru_utc(dt_utc: datetime) -> tuple[datetime, datetime]:
    dt_peru = dt_utc.replace(tzinfo=timezone.utc).astimezone(PERU_TZ)
    inicio_peru = dt_peru.replace(hour=0, minute=0, second=0, microsecond=0)
    inicio_utc = inicio_peru.astimezone(timezone.utc).replace(tzinfo=None)
    return inicio_utc, inicio_utc + timedelta(days=1)


def _guardar_historial(
    db: Session,
    *,
    id_usuario: int | None,
    codigo_servicio: str | None,
    identificador: str,
    nombre_alumno: str | None,
    colegio_alumno: str | None,
    tipo_asistencia: str | None,
    detalle_evento: str | None,
    resultado: str,
    motivo: str | None,
    metodo_registro: str = "QR",
    fue_offline: bool = False,
    fecha_hora: datetime | None = None,
    anio_ciclo: int | None = None,
    hacer_commit: bool = True,
):
    reg = models.HistorialEscaneo(
        id_usuario=id_usuario,
        codigo_servicio=codigo_servicio,
        identificador=(identificador or "-")[:60],
        nombre_alumno=nombre_alumno,
        colegio_alumno=colegio_alumno,
        tipo_asistencia=tipo_asistencia,
        detalle_evento=detalle_evento,
        resultado=resultado,
        motivo=(motivo or "")[:200] or None,
        metodo_registro=metodo_registro,
        fue_offline=fue_offline,
        fecha_hora=fecha_hora or datetime.utcnow(),
        anio_ciclo=anio_ciclo or obtener_anio_activo(db),
    )
    db.add(reg)
    if hacer_commit:
        db.commit()


@router.get("/api/v1/health", tags=["Móvil APK"])
def health_check():
    return {"status": "ok", "hora_utc": datetime.utcnow().isoformat()}


@router.post("/api/v1/asistencia", tags=["Logística y Escáner QR"])
def registrar_asistencia(
    request: schemas.AsistenciaQRRequest,
    db: Session = Depends(get_db),
    usuario_actual: models.Usuario = Depends(obtener_usuario_actual),
):
    anio_actual = obtener_anio_activo(db)
    identificador = (request.qr_token or request.dni or "-").strip()
    metodo_final = "Manual" if request.metodo_registro.strip().lower() == "manual" else "QR"
    fecha_registro = _parsear_fecha_cliente(request.fecha_hora_cliente)
    cod_req = (request.codigo_servicio or "").strip().upper()

    # 1. Validar código de servicio (ADMIN-LIBRE solo para Administrador/Coordinador)
    codigo_srv = None
    if cod_req and cod_req != "ADMIN-LIBRE":
        codigo_srv = db.query(models.CodigoServicio).filter(
            models.CodigoServicio.codigo == cod_req
        ).first()
        if not codigo_srv or not codigo_srv.activo or datetime.utcnow() > codigo_srv.expira_en:
            anio_err = (codigo_srv.anio_ciclo if codigo_srv and codigo_srv.anio_ciclo else anio_actual)
            _guardar_historial(
                db,
                id_usuario=usuario_actual.id_usuario,
                codigo_servicio=cod_req,
                identificador=identificador,
                nombre_alumno=None,
                colegio_alumno=None,
                tipo_asistencia=request.tipo_asistencia,
                detalle_evento=request.detalle_evento,
                resultado="Código inválido",
                motivo="Código de servicio vencido o revocado.",
                metodo_registro=metodo_final,
                fecha_hora=fecha_registro,
                anio_ciclo=anio_err,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Tu código de servicio venció o fue revocado por un Administrador.",
            )
        tipo_final = codigo_srv.tipo_asistencia
        detalle_final = codigo_srv.detalle_evento
        anio_operacion = codigo_srv.anio_ciclo or anio_actual
    else:
        if not _es_usuario_admin(usuario_actual):
            _guardar_historial(
                db,
                id_usuario=usuario_actual.id_usuario,
                codigo_servicio=cod_req or "SIN-CODIGO",
                identificador=identificador,
                nombre_alumno=None,
                colegio_alumno=None,
                tipo_asistencia=request.tipo_asistencia,
                detalle_evento=request.detalle_evento,
                resultado="Código inválido",
                motivo="Intento de registro libre sin ser Administrador o Coordinador.",
                metodo_registro=metodo_final,
                fecha_hora=fecha_registro,
                anio_ciclo=anio_actual,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Solo Administradores o Coordinadores pueden registrar asistencias sin código de servicio.",
            )
        cod_req = "ADMIN-LIBRE"
        tipo_final = request.tipo_asistencia
        detalle_final = request.detalle_evento
        anio_operacion = anio_actual

    # 2. Buscar catequizando en la promoción del código/operación
    alumno = None
    if request.qr_token:
        alumno = db.query(models.Catequizando).filter(
            models.Catequizando.qr_token == request.qr_token.strip(),
            models.Catequizando.anio_ciclo == anio_operacion,
        ).first()
    elif request.dni:
        alumno = db.query(models.Catequizando).filter(
            models.Catequizando.dni == request.dni.strip(),
            models.Catequizando.anio_ciclo == anio_operacion,
        ).first()

    if not alumno:
        _guardar_historial(
            db,
            id_usuario=usuario_actual.id_usuario,
            codigo_servicio=cod_req,
            identificador=identificador,
            nombre_alumno=None,
            colegio_alumno=None,
            tipo_asistencia=tipo_final,
            detalle_evento=detalle_final,
            resultado="No encontrado",
            motivo=f"Código QR o DNI no registrado en la promoción {anio_operacion}.",
            metodo_registro=metodo_final,
            fecha_hora=fecha_registro,
            anio_ciclo=anio_operacion,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Código QR o DNI no encontrado en el directorio de la promoción {anio_operacion}.",
        )

    nombre_alumno = f"{alumno.nombres} {alumno.apellidos}"
    colegio_alumno = (alumno.colegio or "Sin asignar").strip()

    # 3. Validar colegio permitido
    colegio_filtro = (
        codigo_srv.colegio_permitido
        if codigo_srv
        else (request.colegio_permitido or "Todos")
    )
    if colegio_filtro and colegio_filtro != "Todos":
        if colegio_alumno.lower() != colegio_filtro.strip().lower():
            motivo_col = f"Filtro activo solo para {colegio_filtro}. Pertenece a: {colegio_alumno}."
            _guardar_historial(
                db,
                id_usuario=usuario_actual.id_usuario,
                codigo_servicio=cod_req,
                identificador=alumno.dni,
                nombre_alumno=nombre_alumno,
                colegio_alumno=colegio_alumno,
                tipo_asistencia=tipo_final,
                detalle_evento=detalle_final,
                resultado="Bloqueado - Colegio",
                motivo=motivo_col,
                metodo_registro=metodo_final,
                fecha_hora=fecha_registro,
                anio_ciclo=anio_operacion,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Filtro activo solo para {colegio_filtro}. {nombre_alumno} pertenece a: {colegio_alumno}.",
            )

    # 4. Anti-duplicados estricto (mismo día en Hora Perú, tipo y detalle)
    inicio_dia_utc, fin_dia_utc = _rango_dia_peru_utc(fecha_registro)
    ya_registrado = db.query(models.Asistencia).filter(
        models.Asistencia.id_cateq == alumno.id_cateq,
        models.Asistencia.anio_ciclo == anio_operacion,
        models.Asistencia.tipo_asistencia == tipo_final,
        models.Asistencia.detalle_evento == detalle_final,
        models.Asistencia.fecha_hora >= inicio_dia_utc,
        models.Asistencia.fecha_hora < fin_dia_utc,
    ).first()

    if ya_registrado:
        _guardar_historial(
            db,
            id_usuario=usuario_actual.id_usuario,
            codigo_servicio=cod_req,
            identificador=alumno.dni,
            nombre_alumno=nombre_alumno,
            colegio_alumno=colegio_alumno,
            tipo_asistencia=tipo_final,
            detalle_evento=detalle_final,
            resultado="Duplicado",
            motivo=f"Ya tenía asistencia hoy en {tipo_final} ({detalle_final or '-'}).",
            metodo_registro=metodo_final,
            fecha_hora=fecha_registro,
            anio_ciclo=anio_operacion,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{nombre_alumno} ya registró asistencia hoy en {tipo_final}.",
        )

    # 5. Calcular Presente vs Tardanza en Hora Perú
    estado_asis = "Presente"
    if codigo_srv and codigo_srv.hora_limite_tardanza:
        try:
            lim_h, lim_m = map(int, codigo_srv.hora_limite_tardanza.split(":"))
            hora_peru = fecha_registro.replace(tzinfo=timezone.utc).astimezone(PERU_TZ)
            if (hora_peru.hour, hora_peru.minute) > (lim_h, lim_m):
                estado_asis = "Tardanza"
        except Exception:
            pass

    nueva_asistencia = models.Asistencia(
        id_cateq=alumno.id_cateq,
        id_usuario=usuario_actual.id_usuario,
        tipo_asistencia=tipo_final,
        detalle_evento=detalle_final,
        estado=estado_asis,
        metodo_registro=metodo_final,
        fecha_hora=fecha_registro,
        anio_ciclo=anio_operacion,
    )
    db.add(nueva_asistencia)

    _guardar_historial(
        db,
        id_usuario=usuario_actual.id_usuario,
        codigo_servicio=cod_req,
        identificador=alumno.dni,
        nombre_alumno=nombre_alumno,
        colegio_alumno=colegio_alumno,
        tipo_asistencia=tipo_final,
        detalle_evento=detalle_final,
        resultado=estado_asis,
        motivo="Asistencia registrada correctamente.",
        metodo_registro=metodo_final,
        fecha_hora=fecha_registro,
        anio_ciclo=anio_operacion,
        hacer_commit=False,
    )
    db.commit()
    db.refresh(nueva_asistencia)

    # 6. Consultar alertas discretas en la promoción correspondiente
    alertas_pendientes = []
    if (alumno.estado_bautismo or "").strip().lower() == "por bautizar":
        alertas_pendientes.append("Falta bautizarse")

    docs_oblig = db.query(models.DocumentoRequisito).filter(
        models.DocumentoRequisito.es_obligatorio == True
    ).all()
    if docs_oblig:
        entregados = {
            e.id_doc
            for e in db.query(models.Expediente).filter(
                models.Expediente.id_cateq == alumno.id_cateq,
                models.Expediente.anio_ciclo == anio_operacion,
                models.Expediente.estado == "Entregado",
            ).all()
        }
        for d in docs_oblig:
            if d.id_doc not in entregados:
                alertas_pendientes.append(f"Falta {d.nombre_doc}")

    conceptos = db.query(models.ConceptoPago).filter(
        models.ConceptoPago.anio_ciclo == anio_operacion
    ).all()
    if conceptos:
        pagos_alumno = dict(
            db.query(models.Pago.id_concepto, func.sum(models.Pago.monto))
            .filter(
                models.Pago.id_cateq == alumno.id_cateq,
                models.Pago.anio_ciclo == anio_operacion,
            )
            .group_by(models.Pago.id_concepto)
            .all()
        )
        for c in conceptos:
            pagado = float(pagos_alumno.get(c.id_concepto, 0) or 0)
            if pagado < float(c.monto_base):
                alertas_pendientes.append(f"Debe {c.nombre_conc} (S/ {float(c.monto_base) - pagado:.2f})")

    return {
        "mensaje": "Asistencia registrada correctamente",
        "alumno": nombre_alumno,
        "dni": alumno.dni,
        "colegio": colegio_alumno,
        "tipo_asistencia": tipo_final,
        "detalle_evento": detalle_final or "-",
        "estado": estado_asis,
        "metodo_registro": metodo_final,
        "hora_registro": nueva_asistencia.fecha_hora,
        "es_duplicado": False,
        "alertas_pendientes": alertas_pendientes,
    }


@router.get("/api/v1/asistencias", tags=["Logística y Escáner QR"])
def listar_asistencias(
    tipo: str | None = None,
    fecha: str | None = None,
    anio: int | None = None,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(_requerir_asistencias_o_resumen_leer),
):
    anio_obj = anio or obtener_anio_activo(db)
    query = (
        db.query(
            models.Asistencia.id_asis,
            models.Catequizando.dni,
            models.Catequizando.nombres,
            models.Catequizando.apellidos,
            models.Catequizando.colegio,
            models.Asistencia.tipo_asistencia,
            models.Asistencia.detalle_evento,
            models.Asistencia.estado,
            models.Asistencia.metodo_registro,
            models.Asistencia.fecha_hora,
            models.Usuario.nombres.label("registrado_por"),
        )
        .join(models.Catequizando, models.Asistencia.id_cateq == models.Catequizando.id_cateq)
        .outerjoin(models.Usuario, models.Asistencia.id_usuario == models.Usuario.id_usuario)
        .filter(models.Asistencia.anio_ciclo == anio_obj)
    )
    if tipo:
        query = query.filter(models.Asistencia.tipo_asistencia == tipo)

    if fecha:
        try:
            dia_peru = datetime.strptime(fecha.strip(), "%Y-%m-%d").replace(tzinfo=PERU_TZ)
            inicio_utc = dia_peru.astimezone(timezone.utc).replace(tzinfo=None)
            fin_utc = (dia_peru + timedelta(days=1)).astimezone(timezone.utc).replace(tzinfo=None)
            query = query.filter(
                models.Asistencia.fecha_hora >= inicio_utc,
                models.Asistencia.fecha_hora < fin_utc,
            )
        except ValueError:
            pass

    registros = query.order_by(models.Asistencia.fecha_hora.desc()).all()
    return [
        {
            "ID": r.id_asis,
            "DNI": r.dni,
            "Catequizando": f"{r.nombres} {r.apellidos}",
            "Colegio": r.colegio or "Sin asignar",
            "Tipo": r.tipo_asistencia,
            "Actividad": r.detalle_evento or "-",
            "Estado": r.estado or "Presente",
            "Método": r.metodo_registro or "QR",
            "Fecha y Hora": _a_hora_peru(r.fecha_hora),
            "Registrado por": r.registrado_por or "Sistema",
        }
        for r in registros
    ]


@router.delete("/api/v1/asistencias/{id_asis}", tags=["Logística y Escáner QR"])
def eliminar_asistencia(
    id_asis: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("asistencias", "eliminar")),
):
    asis = db.query(models.Asistencia).filter(models.Asistencia.id_asis == id_asis).first()
    if not asis:
        raise HTTPException(status_code=404, detail="Asistencia no encontrada.")

    anio_actual = obtener_anio_activo(db)
    if asis.anio_ciclo != anio_actual:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Esta asistencia pertenece a la promoción {asis.anio_ciclo} (histórica). "
                f"Cambia el Año Operativo a {asis.anio_ciclo} si necesitas eliminarla."
            ),
        )

    db.delete(asis)
    db.commit()
    return {"mensaje": "Asistencia eliminada correctamente."}


@router.get("/api/v1/admin/historial-escaneos", tags=["Logística y Escáner QR"])
def listar_historial_escaneos(
    fecha: str | None = None,
    id_usuario: int | None = None,
    resultado: str | None = None,
    anio: int | None = None,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_admin),
):
    anio_obj = anio or obtener_anio_activo(db)
    query = (
        db.query(
            models.HistorialEscaneo.id_hist,
            models.Usuario.nombres.label("catequista"),
            models.HistorialEscaneo.codigo_servicio,
            models.HistorialEscaneo.identificador,
            models.HistorialEscaneo.nombre_alumno,
            models.HistorialEscaneo.colegio_alumno,
            models.HistorialEscaneo.tipo_asistencia,
            models.HistorialEscaneo.detalle_evento,
            models.HistorialEscaneo.resultado,
            models.HistorialEscaneo.motivo,
            models.HistorialEscaneo.metodo_registro,
            models.HistorialEscaneo.fue_offline,
            models.HistorialEscaneo.fecha_hora,
        )
        .outerjoin(models.Usuario, models.HistorialEscaneo.id_usuario == models.Usuario.id_usuario)
        .filter(models.HistorialEscaneo.anio_ciclo == anio_obj)
    )

    if fecha:
        try:
            dia_peru = datetime.strptime(fecha.strip(), "%Y-%m-%d").replace(tzinfo=PERU_TZ)
            inicio_utc = dia_peru.astimezone(timezone.utc).replace(tzinfo=None)
            fin_utc = (dia_peru + timedelta(days=1)).astimezone(timezone.utc).replace(tzinfo=None)
            query = query.filter(
                models.HistorialEscaneo.fecha_hora >= inicio_utc,
                models.HistorialEscaneo.fecha_hora < fin_utc,
            )
        except ValueError:
            pass

    if id_usuario:
        query = query.filter(models.HistorialEscaneo.id_usuario == id_usuario)
    if resultado:
        query = query.filter(models.HistorialEscaneo.resultado == resultado)

    registros = query.order_by(models.HistorialEscaneo.fecha_hora.desc()).limit(1000).all()
    return [
        {
            "ID": r.id_hist,
            "Fecha y Hora": _a_hora_peru(r.fecha_hora),
            "Catequista": r.catequista or "Sistema",
            "Código Turno": r.codigo_servicio or "-",
            "DNI / QR": r.identificador,
            "Catequizando": r.nombre_alumno or "No identificado",
            "Colegio": r.colegio_alumno or "-",
            "Tipo": r.tipo_asistencia or "-",
            "Evento": r.detalle_evento or "-",
            "Resultado": r.resultado,
            "Motivo": r.motivo or "-",
            "Método": r.metodo_registro or "QR",
            "Origen": "Offline" if r.fue_offline else "Online",
        }
        for r in registros
    ]


@router.post("/api/v1/admin/codigos-servicio", tags=["Móvil APK"])
def crear_codigo_servicio(
    datos: schemas.CodigoServicioCreate,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("accesos", "escribir")),
):
    horas = max(1, min(datos.duracion_horas, 4))
    codigo_gen = f"SRV-{secrets.token_hex(3).upper()}"
    expira = datetime.utcnow() + timedelta(hours=horas)

    nuevo = models.CodigoServicio(
        codigo=codigo_gen,
        tipo_asistencia=datos.tipo_asistencia.strip(),
        detalle_evento=(datos.detalle_evento or "").strip() or None,
        colegio_permitido=(datos.colegio_permitido or "").strip() or "Todos",
        hora_limite_tardanza=(datos.hora_limite_tardanza or "").strip() or None,
        expira_en=expira,
        activo=True,
        anio_ciclo=obtener_anio_activo(db),
    )
    db.add(nuevo)
    db.commit()
    db.refresh(nuevo)

    expira_peru = expira.replace(tzinfo=timezone.utc).astimezone(PERU_TZ)
    return {
        "id_codigo": nuevo.id_codigo,
        "codigo": nuevo.codigo,
        "anio_ciclo": nuevo.anio_ciclo,
        "evento": f"{nuevo.tipo_asistencia} ({nuevo.detalle_evento})" if nuevo.detalle_evento else nuevo.tipo_asistencia,
        "hora_limite_tardanza": nuevo.hora_limite_tardanza or "Sin límite",
        "expira_peru": expira_peru.strftime("%d/%m/%Y %H:%M"),
    }


@router.get("/api/v1/admin/codigos-servicio", tags=["Móvil APK"])
def listar_codigos_servicio(
    anio: int | None = None,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("accesos", "leer")),
):
    anio_obj = anio or obtener_anio_activo(db)
    ahora = datetime.utcnow()
    codigos = (
        db.query(models.CodigoServicio)
        .filter(models.CodigoServicio.anio_ciclo == anio_obj)
        .order_by(models.CodigoServicio.id_codigo.desc())
        .limit(30)
        .all()
    )
    resultado = []
    for c in codigos:
        if not c.activo:
            estado = "Revocado"
        elif ahora > c.expira_en:
            estado = "Expirado"
        else:
            estado = "Activo"
        exp_peru = c.expira_en.replace(tzinfo=timezone.utc).astimezone(PERU_TZ)
        resultado.append({
            "ID": c.id_codigo,
            "Código": c.codigo,
            "Evento": f"{c.tipo_asistencia} ({c.detalle_evento})" if c.detalle_evento else c.tipo_asistencia,
            "Colegio": c.colegio_permitido or "Todos",
            "Tardanza desde": c.hora_limite_tardanza or "-",
            "Expira (Perú)": exp_peru.strftime("%d/%m/%Y %H:%M"),
            "Estado": estado,
        })
    return resultado


@router.put("/api/v1/admin/codigos-servicio/{id_codigo}/revocar", tags=["Móvil APK"])
def revocar_codigo_servicio(
    id_codigo: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_modulo("accesos", "escribir")),
):
    c = db.query(models.CodigoServicio).filter(models.CodigoServicio.id_codigo == id_codigo).first()
    if not c:
        raise HTTPException(status_code=404, detail="Código no encontrado.")
    c.activo = False
    db.commit()
    return {"mensaje": "Código de servicio revocado en vivo."}


@router.post("/api/v1/movil/login", tags=["Móvil APK"])
def login_movil_con_codigo(req: schemas.LoginMovilRequest, db: Session = Depends(get_db)):
    dni_limpio = req.dni.strip()
    usuario = db.query(models.Usuario).filter(models.Usuario.dni == dni_limpio).first()

    if not usuario or not usuario.estado:
        raise HTTPException(status_code=401, detail="DNI no registrado o usuario inactivo.")

    if not usuario.rol:
        raise HTTPException(status_code=403, detail="Esta cuenta no tiene un rol asignado.")

    pass_ok = False
    try:
        pass_ok = security.verificar_password(req.password, usuario.password_hash)
    except Exception:
        pass_ok = False

    # Migración automática: si aún existía una clave antigua en texto plano, se encripta a bcrypt
    if not pass_ok and usuario.password_hash == req.password:
        usuario.password_hash = security.obtener_hash_password(req.password)
        db.commit()
        pass_ok = True

    if not pass_ok:
        raise HTTPException(status_code=401, detail="Contraseña incorrecta.")

    rol_norm = normalizar_rol(usuario.rol.nombre_rol)
    nombre_rol = ROLES_OFICIALES[rol_norm][0] if rol_norm in ROLES_OFICIALES else usuario.rol.nombre_rol
    token = security.crear_token_acceso(data={
        "sub": usuario.dni,
        "id_rol": usuario.id_rol,
        "id_usuario": usuario.id_usuario,
        "rol": nombre_rol,
    })

    es_admin = rol_norm in ROLES_ADMIN
    codigo_limpio = (req.codigo_servicio or "").strip().upper()
    anio_actual = obtener_anio_activo(db)

    if es_admin and not codigo_limpio:
        return {
            "mensaje": "Turno de Administrador iniciado",
            "access_token": token,
            "token_type": "bearer",
            "id_usuario": usuario.id_usuario,
            "usuario": usuario.nombres,
            "rol": nombre_rol,
            "codigo_servicio": "ADMIN-LIBRE",
            "tipo_asistencia": "Catequesis",
            "colegio_permitido": "Todos",
            "detalle_evento": None,
            "hora_limite_tardanza": None,
            "segundos_restantes": 14400,
            "anio_ciclo": anio_actual,
        }

    if not codigo_limpio:
        raise HTTPException(status_code=403, detail="Debes ingresar el Código de Servicio del día.")

    cod = db.query(models.CodigoServicio).filter(
        models.CodigoServicio.codigo == codigo_limpio
    ).first()

    if not cod or not cod.activo:
        raise HTTPException(status_code=403, detail="Código de servicio inválido o revocado.")

    ahora = datetime.utcnow()
    if ahora > cod.expira_en:
        raise HTTPException(status_code=403, detail="El código de servicio ya expiró.")

    segundos_restantes = int((cod.expira_en - ahora).total_seconds())

    return {
        "mensaje": "Turno iniciado",
        "access_token": token,
        "token_type": "bearer",
        "id_usuario": usuario.id_usuario,
        "usuario": usuario.nombres,
        "rol": nombre_rol,
        "codigo_servicio": cod.codigo,
        "tipo_asistencia": cod.tipo_asistencia,
        "colegio_permitido": cod.colegio_permitido or "Todos",
        "detalle_evento": cod.detalle_evento,
        "hora_limite_tardanza": cod.hora_limite_tardanza,
        "segundos_restantes": segundos_restantes,
        "anio_ciclo": cod.anio_ciclo or anio_actual,
    }


@router.get("/api/v1/movil/catequizandos/buscar", tags=["Móvil APK"])
def buscar_catequizando_movil(
    q: str,
    anio: int | None = None,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(obtener_usuario_actual),
):
    anio_obj = anio or obtener_anio_activo(db)
    termino = f"%{q.strip()}%"
    resultados = db.query(models.Catequizando).filter(
        models.Catequizando.anio_ciclo == anio_obj,
        (models.Catequizando.dni.ilike(termino)) |
        (models.Catequizando.nombres.ilike(termino)) |
        (models.Catequizando.apellidos.ilike(termino)),
    ).limit(15).all()

    return [
        {
            "dni": c.dni,
            "nombres": c.nombres,
            "apellidos": c.apellidos,
            "nombre_completo": f"{c.nombres} {c.apellidos}",
        }
        for c in resultados
    ]


@router.get("/api/v1/movil/padron-offline", tags=["Móvil APK"])
def descargar_padron_offline(
    anio: int | None = None,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(obtener_usuario_actual),
):
    """
    Descarga ligera del directorio del año indicado (o activo) incluyendo alertas de bautismo,
    documentos obligatorios faltantes y deudas para validar sin internet.
    """
    anio_obj = anio or obtener_anio_activo(db)
    jovenes = db.query(models.Catequizando).filter(
        models.Catequizando.anio_ciclo == anio_obj
    ).all()
    docs_oblig = db.query(models.DocumentoRequisito).filter(
        models.DocumentoRequisito.es_obligatorio == True
    ).all()
    conceptos = db.query(models.ConceptoPago).filter(
        models.ConceptoPago.anio_ciclo == anio_obj
    ).all()

    entregados_rows = db.query(
        models.Expediente.id_cateq,
        models.Expediente.id_doc,
    ).filter(
        models.Expediente.estado == "Entregado",
        models.Expediente.anio_ciclo == anio_obj,
    ).all()
    mapa_entregados = {(r[0], r[1]) for r in entregados_rows}

    pagos_rows = (
        db.query(
            models.Pago.id_cateq,
            models.Pago.id_concepto,
            func.sum(models.Pago.monto),
        )
        .filter(models.Pago.anio_ciclo == anio_obj)
        .group_by(models.Pago.id_cateq, models.Pago.id_concepto)
        .all()
    )
    mapa_pagos = {(r[0], r[1]): float(r[2] or 0) for r in pagos_rows}

    lista_out = []
    for j in jovenes:
        alertas = []
        if (j.estado_bautismo or "").strip().lower() == "por bautizar":
            alertas.append("Falta bautizarse")
        for d in docs_oblig:
            if (j.id_cateq, d.id_doc) not in mapa_entregados:
                alertas.append(f"Falta {d.nombre_doc}")
        for c in conceptos:
            pagado = mapa_pagos.get((j.id_cateq, c.id_concepto), 0.0)
            if pagado < float(c.monto_base):
                alertas.append(f"Debe {c.nombre_conc} (S/ {float(c.monto_base) - pagado:.2f})")

        lista_out.append({
            "dni": j.dni,
            "qr_token": j.qr_token,
            "nombres": j.nombres,
            "apellidos": j.apellidos,
            "colegio": j.colegio or "Sin asignar",
            "grupo": j.grupo or "Sin asignar",
            "bautismo": j.estado_bautismo or "Bautizado",
            "alertas": alertas,
        })

    return {
        "anio": anio_obj,
        "total": len(lista_out),
        "actualizado_peru": _a_hora_peru(datetime.utcnow()),
        "catequizandos": lista_out,
    }


@router.post("/api/v1/asistencias/lote", tags=["Móvil APK"])
def registrar_asistencias_lote(
    items: List[schemas.AsistenciaQRRequest],
    db: Session = Depends(get_db),
    usuario_actual: models.Usuario = Depends(obtener_usuario_actual),
):
    """
    Sincroniza la cola offline en lote respetando el anio_ciclo del código SRV-*:
    - En tabla asistencias: solo inserta registros válidos y SIN duplicados.
    - En tabla historial_escaneos: guarda TODOS los intentos para auditoría.
    """
    anio_actual = obtener_anio_activo(db)
    es_admin = _es_usuario_admin(usuario_actual)
    registrados = 0
    duplicados = 0
    rechazados = 0
    detalles = []

    for req in items:
        identificador = (req.qr_token or req.dni or "-").strip()
        metodo_final = "Manual" if req.metodo_registro.strip().lower() == "manual" else "QR"
        fecha_registro = _parsear_fecha_cliente(req.fecha_hora_cliente)
        cod_req = (req.codigo_servicio or "").strip().upper()

        codigo_srv = None
        if cod_req and cod_req != "ADMIN-LIBRE":
            codigo_srv = db.query(models.CodigoServicio).filter(
                models.CodigoServicio.codigo == cod_req
            ).first()
            if not codigo_srv or not codigo_srv.activo or fecha_registro > codigo_srv.expira_en:
                rechazados += 1
                anio_err = (codigo_srv.anio_ciclo if codigo_srv and codigo_srv.anio_ciclo else anio_actual)
                motivo = "Código de servicio revocado o vencido al momento del escaneo."
                _guardar_historial(
                    db,
                    id_usuario=usuario_actual.id_usuario,
                    codigo_servicio=cod_req,
                    identificador=identificador,
                    nombre_alumno=None,
                    colegio_alumno=None,
                    tipo_asistencia=req.tipo_asistencia,
                    detalle_evento=req.detalle_evento,
                    resultado="Código inválido",
                    motivo=motivo,
                    metodo_registro=metodo_final,
                    fue_offline=True,
                    fecha_hora=fecha_registro,
                    anio_ciclo=anio_err,
                    hacer_commit=False,
                )
                detalles.append({"identificador": identificador, "resultado": "rechazado", "motivo": motivo})
                continue
            tipo_final = codigo_srv.tipo_asistencia
            detalle_final = codigo_srv.detalle_evento
            anio_operacion = codigo_srv.anio_ciclo or anio_actual
        else:
            if not es_admin:
                rechazados += 1
                motivo = "Solo Administradores o Coordinadores pueden registrar sin código de servicio."
                _guardar_historial(
                    db,
                    id_usuario=usuario_actual.id_usuario,
                    codigo_servicio=cod_req or "SIN-CODIGO",
                    identificador=identificador,
                    nombre_alumno=None,
                    colegio_alumno=None,
                    tipo_asistencia=req.tipo_asistencia,
                    detalle_evento=req.detalle_evento,
                    resultado="Código inválido",
                    motivo=motivo,
                    metodo_registro=metodo_final,
                    fue_offline=True,
                    fecha_hora=fecha_registro,
                    anio_ciclo=anio_actual,
                    hacer_commit=False,
                )
                detalles.append({"identificador": identificador, "resultado": "rechazado", "motivo": motivo})
                continue
            cod_req = "ADMIN-LIBRE"
            tipo_final = req.tipo_asistencia
            detalle_final = req.detalle_evento
            anio_operacion = anio_actual

        alumno = None
        if req.qr_token:
            alumno = db.query(models.Catequizando).filter(
                models.Catequizando.qr_token == req.qr_token.strip(),
                models.Catequizando.anio_ciclo == anio_operacion,
            ).first()
        elif req.dni:
            alumno = db.query(models.Catequizando).filter(
                models.Catequizando.dni == req.dni.strip(),
                models.Catequizando.anio_ciclo == anio_operacion,
            ).first()

        if not alumno:
            rechazados += 1
            motivo = f"QR o DNI no encontrado en la promoción {anio_operacion}."
            _guardar_historial(
                db,
                id_usuario=usuario_actual.id_usuario,
                codigo_servicio=cod_req,
                identificador=identificador,
                nombre_alumno=None,
                colegio_alumno=None,
                tipo_asistencia=tipo_final,
                detalle_evento=detalle_final,
                resultado="No encontrado",
                motivo=motivo,
                metodo_registro=metodo_final,
                fue_offline=True,
                fecha_hora=fecha_registro,
                anio_ciclo=anio_operacion,
                hacer_commit=False,
            )
            detalles.append({"identificador": identificador, "resultado": "rechazado", "motivo": motivo})
            continue

        nombre_alumno = f"{alumno.nombres} {alumno.apellidos}"
        colegio_alumno = (alumno.colegio or "Sin asignar").strip()

        colegio_filtro = (
            codigo_srv.colegio_permitido
            if codigo_srv
            else (req.colegio_permitido or "Todos")
        )
        if colegio_filtro and colegio_filtro != "Todos":
            if colegio_alumno.lower() != colegio_filtro.strip().lower():
                rechazados += 1
                motivo = f"Colegio no permitido ({colegio_alumno} != {colegio_filtro})."
                _guardar_historial(
                    db,
                    id_usuario=usuario_actual.id_usuario,
                    codigo_servicio=cod_req,
                    identificador=alumno.dni,
                    nombre_alumno=nombre_alumno,
                    colegio_alumno=colegio_alumno,
                    tipo_asistencia=tipo_final,
                    detalle_evento=detalle_final,
                    resultado="Bloqueado - Colegio",
                    motivo=motivo,
                    metodo_registro=metodo_final,
                    fue_offline=True,
                    fecha_hora=fecha_registro,
                    anio_ciclo=anio_operacion,
                    hacer_commit=False,
                )
                detalles.append({
                    "identificador": alumno.dni,
                    "alumno": nombre_alumno,
                    "resultado": "rechazado",
                    "motivo": motivo,
                })
                continue

        inicio_dia_utc, fin_dia_utc = _rango_dia_peru_utc(fecha_registro)
        ya_registrado = db.query(models.Asistencia).filter(
            models.Asistencia.id_cateq == alumno.id_cateq,
            models.Asistencia.anio_ciclo == anio_operacion,
            models.Asistencia.tipo_asistencia == tipo_final,
            models.Asistencia.detalle_evento == detalle_final,
            models.Asistencia.fecha_hora >= inicio_dia_utc,
            models.Asistencia.fecha_hora < fin_dia_utc,
        ).first()

        if ya_registrado:
            duplicados += 1
            motivo = "Ya tenía asistencia registrada hoy en este evento."
            _guardar_historial(
                db,
                id_usuario=usuario_actual.id_usuario,
                codigo_servicio=cod_req,
                identificador=alumno.dni,
                nombre_alumno=nombre_alumno,
                colegio_alumno=colegio_alumno,
                tipo_asistencia=tipo_final,
                detalle_evento=detalle_final,
                resultado="Duplicado",
                motivo=motivo,
                metodo_registro=metodo_final,
                fue_offline=True,
                fecha_hora=fecha_registro,
                anio_ciclo=anio_operacion,
                hacer_commit=False,
            )
            detalles.append({
                "identificador": alumno.dni,
                "alumno": nombre_alumno,
                "resultado": "duplicado",
                "motivo": motivo,
            })
            continue

        estado_asis = "Presente"
        if codigo_srv and codigo_srv.hora_limite_tardanza:
            try:
                lim_h, lim_m = map(int, codigo_srv.hora_limite_tardanza.split(":"))
                hora_peru = fecha_registro.replace(tzinfo=timezone.utc).astimezone(PERU_TZ)
                if (hora_peru.hour, hora_peru.minute) > (lim_h, lim_m):
                    estado_asis = "Tardanza"
            except Exception:
                pass

        nueva = models.Asistencia(
            id_cateq=alumno.id_cateq,
            id_usuario=usuario_actual.id_usuario,
            tipo_asistencia=tipo_final,
            detalle_evento=detalle_final,
            estado=estado_asis,
            metodo_registro=metodo_final,
            fecha_hora=fecha_registro,
            anio_ciclo=anio_operacion,
        )
        db.add(nueva)
        _guardar_historial(
            db,
            id_usuario=usuario_actual.id_usuario,
            codigo_servicio=cod_req,
            identificador=alumno.dni,
            nombre_alumno=nombre_alumno,
            colegio_alumno=colegio_alumno,
            tipo_asistencia=tipo_final,
            detalle_evento=detalle_final,
            resultado=estado_asis,
            motivo="Sincronizado desde modo offline.",
            metodo_registro=metodo_final,
            fue_offline=True,
            fecha_hora=fecha_registro,
            anio_ciclo=anio_operacion,
            hacer_commit=False,
        )
        db.flush()
        registrados += 1
        detalles.append({
            "identificador": alumno.dni,
            "alumno": nombre_alumno,
            "resultado": "registrado",
            "estado": estado_asis,
        })

    db.commit()
    return {
        "total_recibidos": len(items),
        "registrados": registrados,
        "duplicados": duplicados,
        "rechazados": rechazados,
        "detalles": detalles,
    }