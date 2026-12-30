import secrets
from datetime import datetime, timedelta, timezone
from typing import List
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
import models
import schemas
import security
from database import get_db
from routers.rt_auth import (
    _LIMITE_LOGIN_DNI,
    _LIMITE_LOGIN_IP,
    _LIMITE_LOGIN_PAR,
    _LIMITE_TMP_USUARIO,
    _ahora_utc_naive,
    _es_cuenta_sistema,
    _limpiar_fallos,
    _obtener_ip_cliente,
    _registrar_fallo,
    _verificar_bloqueo,
    _verificar_password_seguro,
)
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

TIPOS_ASISTENCIA_MAP = {
    "catequesis": "Catequesis",
    "misa": "Misa",
    "actividad parroquial": "Actividad Parroquial",
}
MAX_ITEMS_LOTE = 500


def _normalizar_tipo_asistencia(raw: str | None) -> str | None:
    clave = (raw or "").strip().lower()
    return TIPOS_ASISTENCIA_MAP.get(clave)


def _validar_hora_hhmm(raw: str | None) -> str | None:
    texto = (raw or "").strip()
    if not texto:
        return None
    partes = texto.split(":")
    if len(partes) != 2 or not (partes[0].isdigit() and partes[1].isdigit()):
        raise HTTPException(
            status_code=400,
            detail="Formato de hora límite inválido (usa HH:MM, ej: 15:15).",
        )
    hh, mm = int(partes[0]), int(partes[1])
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise HTTPException(
            status_code=400,
            detail="Hora límite fuera de rango (00:00 a 23:59).",
        )
    return f"{hh:02d}:{mm:02d}"


def _puede_ver_montos_deuda(usuario: models.Usuario) -> bool:
    permisos = calcular_permisos_efectivos(usuario)
    return "leer" in permisos.get("tesoreria", [])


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
        return _ahora_utc_naive()
    try:
        dt_cli = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt_cli.tzinfo is not None:
            return dt_cli.astimezone(timezone.utc).replace(tzinfo=None)
        return dt_cli
    except Exception:
        return _ahora_utc_naive()


def _rango_dia_peru_utc(dt_utc: datetime) -> tuple[datetime, datetime]:
    dt_peru = dt_utc.replace(tzinfo=timezone.utc).astimezone(PERU_TZ)
    inicio_peru = dt_peru.replace(hour=0, minute=0, second=0, microsecond=0)
    inicio_utc = inicio_peru.astimezone(timezone.utc).replace(tzinfo=None)
    return inicio_utc, inicio_utc + timedelta(days=1)


def _buscar_asistencia_duplicada(
    db: Session,
    *,
    id_cateq: int,
    anio_ciclo: int,
    tipo_asistencia: str,
    detalle_evento: str | None,
    fecha_registro: datetime,
):
    query = db.query(models.Asistencia).filter(
        models.Asistencia.id_cateq == id_cateq,
        models.Asistencia.anio_ciclo == anio_ciclo,
        func.lower(models.Asistencia.tipo_asistencia) == tipo_asistencia.strip().lower(),
    )
    if detalle_evento:
        # Cada tema, misa o actividad se contabiliza una sola vez por promoción
        query = query.filter(
            func.lower(models.Asistencia.detalle_evento) == detalle_evento.strip().lower()
        )
    else:
        inicio_dia_utc, fin_dia_utc = _rango_dia_peru_utc(fecha_registro)
        query = query.filter(
            models.Asistencia.detalle_evento.is_(None),
            models.Asistencia.fecha_hora >= inicio_dia_utc,
            models.Asistencia.fecha_hora < fin_dia_utc,
        )
    return query.first()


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
        fecha_hora=fecha_hora or _ahora_utc_naive(),
        anio_ciclo=anio_ciclo or obtener_anio_activo(db),
    )
    db.add(reg)
    if hacer_commit:
        db.commit()


@router.get("/api/v1/health", tags=["Móvil APK"])
def health_check():
    return {"status": "ok", "hora_utc": _ahora_utc_naive().isoformat()}


@router.post("/api/v1/asistencia", tags=["Logística y Escáner QR"])
def registrar_asistencia(
    request: schemas.AsistenciaQRRequest,
    db: Session = Depends(get_db),
    usuario_actual: models.Usuario = Depends(obtener_usuario_actual),
):
    anio_actual = obtener_anio_activo(db)
    identificador = (request.qr_token or request.dni or "-").strip()
    metodo_final = "Manual" if request.metodo_registro.strip().lower() == "manual" else "QR"
    # En registro online manda el reloj del servidor para evitar desfases o manipulación horaria
    fecha_registro = _ahora_utc_naive()
    cod_req = (request.codigo_servicio or "").strip().upper()

    # 1. Validar código de servicio (ADMIN-LIBRE solo para Administrador/Coordinador)
    codigo_srv = None
    if cod_req and cod_req != "ADMIN-LIBRE":
        codigo_srv = db.query(models.CodigoServicio).filter(
            models.CodigoServicio.codigo == cod_req
        ).first()
        if not codigo_srv or not codigo_srv.activo or fecha_registro > codigo_srv.expira_en:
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
        tipo_raw = codigo_srv.tipo_asistencia
        detalle_raw = codigo_srv.detalle_evento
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
        tipo_raw = request.tipo_asistencia
        detalle_raw = request.detalle_evento
        anio_operacion = anio_actual

    tipo_final = _normalizar_tipo_asistencia(tipo_raw)
    detalle_final = (detalle_raw or "").strip()
    if not tipo_final:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tipo de asistencia inválido. Usa: Catequesis, Misa o Actividad Parroquial.",
        )
    if not detalle_final:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selecciona el evento o tema específico (ej: Tema 1, Misa 1 o Bienvenida) antes de registrar.",
        )

    # 2. Buscar catequizando en la promoción del código/operación
    alumno = None
    qr_limpio = (request.qr_token or "").strip()
    dni_limpio = (request.dni or "").strip()
    if qr_limpio:
        alumno = db.query(models.Catequizando).filter(
            models.Catequizando.qr_token == qr_limpio,
            models.Catequizando.anio_ciclo == anio_operacion,
        ).first()
    elif dni_limpio:
        alumno = db.query(models.Catequizando).filter(
            models.Catequizando.dni == dni_limpio,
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

    # 4. Anti-duplicados estricto por evento/tema dentro de toda la promoción
    ya_registrado = _buscar_asistencia_duplicada(
        db,
        id_cateq=alumno.id_cateq,
        anio_ciclo=anio_operacion,
        tipo_asistencia=tipo_final,
        detalle_evento=detalle_final,
        fecha_registro=fecha_registro,
    )

    if ya_registrado:
        fecha_prev = _a_hora_peru(ya_registrado.fecha_hora)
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
            motivo=f"Ya tenía asistencia en {tipo_final} ({detalle_final}) el {fecha_prev}.",
            metodo_registro=metodo_final,
            fecha_hora=fecha_registro,
            anio_ciclo=anio_operacion,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{nombre_alumno} ya registró asistencia en {tipo_final} ({detalle_final}) el {fecha_prev}.",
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
    try:
        db.commit()
        db.refresh(nueva_asistencia)
    except IntegrityError:
        db.rollback()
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
            motivo=f"Escaneo simultáneo duplicado en {tipo_final} ({detalle_final}).",
            metodo_registro=metodo_final,
            fecha_hora=fecha_registro,
            anio_ciclo=anio_operacion,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{nombre_alumno} ya registró asistencia en {tipo_final} ({detalle_final}).",
        )

    # 6. Consultar alertas discretas en la promoción correspondiente
    ver_montos = _puede_ver_montos_deuda(usuario_actual)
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
                if ver_montos:
                    alertas_pendientes.append(f"Debe {c.nombre_conc} (S/ {float(c.monto_base) - pagado:.2f})")
                else:
                    alertas_pendientes.append(f"Pago pendiente: {c.nombre_conc}")

    return {
        "mensaje": "Asistencia registrada correctamente",
        "alumno": nombre_alumno,
        "dni": alumno.dni,
        "colegio": colegio_alumno,
        "tipo_asistencia": tipo_final,
        "detalle_evento": detalle_final,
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
            raise HTTPException(
                status_code=400,
                detail="Formato de fecha inválido (usa YYYY-MM-DD).",
            )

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
            raise HTTPException(
                status_code=400,
                detail="Formato de fecha inválido (usa YYYY-MM-DD).",
            )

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
    tipo_final = _normalizar_tipo_asistencia(datos.tipo_asistencia)
    if not tipo_final:
        raise HTTPException(
            status_code=400,
            detail="Tipo de asistencia inválido. Usa: Catequesis, Misa o Actividad Parroquial.",
        )

    detalle_limpio = (datos.detalle_evento or "").strip()
    if not detalle_limpio:
        raise HTTPException(
            status_code=400,
            detail="Selecciona el evento o tema específico (ej: Tema 1, Misa 1 o Bienvenida).",
        )

    hora_limite = _validar_hora_hhmm(datos.hora_limite_tardanza)
    horas = max(1, min(datos.duracion_horas, 4))
    expira = _ahora_utc_naive() + timedelta(hours=horas)
    anio_actual = obtener_anio_activo(db)

    nuevo = None
    for _ in range(5):
        codigo_gen = f"SRV-{secrets.token_hex(4).upper()}"
        candidato = models.CodigoServicio(
            codigo=codigo_gen,
            tipo_asistencia=tipo_final,
            detalle_evento=detalle_limpio,
            colegio_permitido=(datos.colegio_permitido or "").strip() or "Todos",
            hora_limite_tardanza=hora_limite,
            expira_en=expira,
            activo=True,
            anio_ciclo=anio_actual,
        )
        db.add(candidato)
        try:
            db.commit()
            db.refresh(candidato)
            nuevo = candidato
            break
        except IntegrityError:
            db.rollback()

    if nuevo is None:
        raise HTTPException(
            status_code=500,
            detail="No se pudo generar un código único. Intenta nuevamente.",
        )

    expira_peru = expira.replace(tzinfo=timezone.utc).astimezone(PERU_TZ)
    return {
        "id_codigo": nuevo.id_codigo,
        "codigo": nuevo.codigo,
        "anio_ciclo": nuevo.anio_ciclo,
        "evento": f"{nuevo.tipo_asistencia} ({nuevo.detalle_evento})",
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
    ahora = _ahora_utc_naive()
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
def login_movil_con_codigo(
    req: schemas.LoginMovilRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    ip = _obtener_ip_cliente(request)
    dni_limpio = req.dni.strip()
    clave_par = f"login_par:{ip}:{dni_limpio}"
    clave_ip = f"login_ip:{ip}"
    clave_dni = f"login_dni:{dni_limpio}"
    _verificar_bloqueo([clave_par, clave_ip, clave_dni])

    usuario = db.query(models.Usuario).filter(
        models.Usuario.dni == dni_limpio,
        models.Usuario.estado == True,
    ).first()

    if (
        not usuario
        or _es_cuenta_sistema(usuario)
        or not _verificar_password_seguro(req.password, usuario.password_hash)
    ):
        _registrar_fallo([
            (clave_par, _LIMITE_LOGIN_PAR),
            (clave_ip, _LIMITE_LOGIN_IP),
            (clave_dni, _LIMITE_LOGIN_DNI),
        ])
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="DNI o contraseña incorrectos.",
        )

    if not usuario.rol:
        raise HTTPException(status_code=403, detail="Esta cuenta no tiene un rol asignado.")

    _limpiar_fallos([clave_par, clave_dni])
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

    clave_srv = f"srv_usr:{usuario.id_usuario}"
    _verificar_bloqueo([clave_srv])

    cod = db.query(models.CodigoServicio).filter(
        models.CodigoServicio.codigo == codigo_limpio
    ).first()

    if not cod or not cod.activo:
        _registrar_fallo([(clave_srv, _LIMITE_TMP_USUARIO)])
        raise HTTPException(status_code=403, detail="Código de servicio inválido o revocado.")

    ahora = _ahora_utc_naive()
    if ahora > cod.expira_en:
        _registrar_fallo([(clave_srv, _LIMITE_TMP_USUARIO)])
        raise HTTPException(status_code=403, detail="El código de servicio ya expiró.")

    _limpiar_fallos([clave_srv])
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
    usuario_actual: models.Usuario = Depends(obtener_usuario_actual),
):
    """
    Descarga ligera del directorio del año indicado (o activo) incluyendo alertas de bautismo,
    documentos obligatorios faltantes y estado de pagos para validar sin internet.
    Solo roles con lectura en Tesorería ven el monto exacto en soles.
    """
    anio_obj = anio or obtener_anio_activo(db)
    ver_montos = _puede_ver_montos_deuda(usuario_actual)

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
                if ver_montos:
                    alertas.append(f"Debe {c.nombre_conc} (S/ {float(c.monto_base) - pagado:.2f})")
                else:
                    alertas.append(f"Pago pendiente: {c.nombre_conc}")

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
        "incluye_montos": ver_montos,
        "actualizado_peru": _a_hora_peru(_ahora_utc_naive()),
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
    - En tabla asistencias: solo inserta registros válidos y SIN duplicados por evento/tema.
    - En tabla historial_escaneos: guarda TODOS los intentos para auditoría.
    """
    if len(items) > MAX_ITEMS_LOTE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"El lote máximo permitido por sincronización es de {MAX_ITEMS_LOTE} registros.",
        )

    ahora = _ahora_utc_naive()
    anio_actual = obtener_anio_activo(db)
    es_admin = _es_usuario_admin(usuario_actual)
    registrados = 0
    duplicados = 0
    rechazados = 0
    detalles = []
    vistos_en_lote: set[tuple[int, int, str, str]] = set()
    hist_no_asis: list[dict] = []
    cola_validos: list[dict] = []

    for req in items:
        identificador = (req.qr_token or req.dni or "-").strip()
        metodo_final = "Manual" if req.metodo_registro.strip().lower() == "manual" else "QR"
        fecha_registro = _parsear_fecha_cliente(req.fecha_hora_cliente)
        cod_req = (req.codigo_servicio or "").strip().upper()

        if fecha_registro > ahora + timedelta(minutes=10):
            rechazados += 1
            motivo = "La fecha del dispositivo está adelantada respecto al servidor."
            hist_no_asis.append({
                "id_usuario": usuario_actual.id_usuario,
                "codigo_servicio": cod_req or "SIN-CODIGO",
                "identificador": identificador,
                "nombre_alumno": None,
                "colegio_alumno": None,
                "tipo_asistencia": req.tipo_asistencia,
                "detalle_evento": req.detalle_evento,
                "resultado": "Fecha inválida",
                "motivo": motivo,
                "metodo_registro": metodo_final,
                "fue_offline": True,
                "fecha_hora": ahora,
                "anio_ciclo": anio_actual,
            })
            detalles.append({"identificador": identificador, "resultado": "rechazado", "motivo": motivo})
            continue

        codigo_srv = None
        if cod_req and cod_req != "ADMIN-LIBRE":
            codigo_srv = db.query(models.CodigoServicio).filter(
                models.CodigoServicio.codigo == cod_req
            ).first()
            if not codigo_srv or not codigo_srv.activo or fecha_registro > codigo_srv.expira_en:
                rechazados += 1
                anio_err = (codigo_srv.anio_ciclo if codigo_srv and codigo_srv.anio_ciclo else anio_actual)
                motivo = "Código de servicio revocado o vencido al momento del escaneo."
                hist_no_asis.append({
                    "id_usuario": usuario_actual.id_usuario,
                    "codigo_servicio": cod_req,
                    "identificador": identificador,
                    "nombre_alumno": None,
                    "colegio_alumno": None,
                    "tipo_asistencia": req.tipo_asistencia,
                    "detalle_evento": req.detalle_evento,
                    "resultado": "Código inválido",
                    "motivo": motivo,
                    "metodo_registro": metodo_final,
                    "fue_offline": True,
                    "fecha_hora": fecha_registro,
                    "anio_ciclo": anio_err,
                })
                detalles.append({"identificador": identificador, "resultado": "rechazado", "motivo": motivo})
                continue
            tipo_raw = codigo_srv.tipo_asistencia
            detalle_raw = codigo_srv.detalle_evento
            anio_operacion = codigo_srv.anio_ciclo or anio_actual
        else:
            if not es_admin:
                rechazados += 1
                motivo = "Solo Administradores o Coordinadores pueden registrar sin código de servicio."
                hist_no_asis.append({
                    "id_usuario": usuario_actual.id_usuario,
                    "codigo_servicio": cod_req or "SIN-CODIGO",
                    "identificador": identificador,
                    "nombre_alumno": None,
                    "colegio_alumno": None,
                    "tipo_asistencia": req.tipo_asistencia,
                    "detalle_evento": req.detalle_evento,
                    "resultado": "Código inválido",
                    "motivo": motivo,
                    "metodo_registro": metodo_final,
                    "fue_offline": True,
                    "fecha_hora": fecha_registro,
                    "anio_ciclo": anio_actual,
                })
                detalles.append({"identificador": identificador, "resultado": "rechazado", "motivo": motivo})
                continue
            cod_req = "ADMIN-LIBRE"
            tipo_raw = req.tipo_asistencia
            detalle_raw = req.detalle_evento
            anio_operacion = anio_actual

        tipo_final = _normalizar_tipo_asistencia(tipo_raw)
        detalle_final = (detalle_raw or "").strip()
        if not tipo_final or not detalle_final:
            rechazados += 1
            motivo = "Falta tipo de asistencia válido o evento/tema específico."
            hist_no_asis.append({
                "id_usuario": usuario_actual.id_usuario,
                "codigo_servicio": cod_req,
                "identificador": identificador,
                "nombre_alumno": None,
                "colegio_alumno": None,
                "tipo_asistencia": tipo_raw,
                "detalle_evento": detalle_raw,
                "resultado": "Datos incompletos",
                "motivo": motivo,
                "metodo_registro": metodo_final,
                "fue_offline": True,
                "fecha_hora": fecha_registro,
                "anio_ciclo": anio_operacion,
            })
            detalles.append({"identificador": identificador, "resultado": "rechazado", "motivo": motivo})
            continue

        alumno = None
        qr_limpio = (req.qr_token or "").strip()
        dni_limpio = (req.dni or "").strip()
        if qr_limpio:
            alumno = db.query(models.Catequizando).filter(
                models.Catequizando.qr_token == qr_limpio,
                models.Catequizando.anio_ciclo == anio_operacion,
            ).first()
        elif dni_limpio:
            alumno = db.query(models.Catequizando).filter(
                models.Catequizando.dni == dni_limpio,
                models.Catequizando.anio_ciclo == anio_operacion,
            ).first()

        if not alumno:
            rechazados += 1
            motivo = f"QR o DNI no encontrado en la promoción {anio_operacion}."
            hist_no_asis.append({
                "id_usuario": usuario_actual.id_usuario,
                "codigo_servicio": cod_req,
                "identificador": identificador,
                "nombre_alumno": None,
                "colegio_alumno": None,
                "tipo_asistencia": tipo_final,
                "detalle_evento": detalle_final,
                "resultado": "No encontrado",
                "motivo": motivo,
                "metodo_registro": metodo_final,
                "fue_offline": True,
                "fecha_hora": fecha_registro,
                "anio_ciclo": anio_operacion,
            })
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
                hist_no_asis.append({
                    "id_usuario": usuario_actual.id_usuario,
                    "codigo_servicio": cod_req,
                    "identificador": alumno.dni,
                    "nombre_alumno": nombre_alumno,
                    "colegio_alumno": colegio_alumno,
                    "tipo_asistencia": tipo_final,
                    "detalle_evento": detalle_final,
                    "resultado": "Bloqueado - Colegio",
                    "motivo": motivo,
                    "metodo_registro": metodo_final,
                    "fue_offline": True,
                    "fecha_hora": fecha_registro,
                    "anio_ciclo": anio_operacion,
                })
                detalles.append({
                    "identificador": alumno.dni,
                    "alumno": nombre_alumno,
                    "resultado": "rechazado",
                    "motivo": motivo,
                })
                continue

        clave_evento = (
            alumno.id_cateq,
            anio_operacion,
            tipo_final.lower(),
            detalle_final.lower(),
        )
        if clave_evento in vistos_en_lote:
            duplicados += 1
            motivo = f"Registro repetido dentro del mismo lote para {tipo_final} ({detalle_final})."
            hist_no_asis.append({
                "id_usuario": usuario_actual.id_usuario,
                "codigo_servicio": cod_req,
                "identificador": alumno.dni,
                "nombre_alumno": nombre_alumno,
                "colegio_alumno": colegio_alumno,
                "tipo_asistencia": tipo_final,
                "detalle_evento": detalle_final,
                "resultado": "Duplicado",
                "motivo": motivo,
                "metodo_registro": metodo_final,
                "fue_offline": True,
                "fecha_hora": fecha_registro,
                "anio_ciclo": anio_operacion,
            })
            detalles.append({
                "identificador": alumno.dni,
                "alumno": nombre_alumno,
                "resultado": "duplicado",
                "motivo": motivo,
            })
            continue

        ya_registrado = _buscar_asistencia_duplicada(
            db,
            id_cateq=alumno.id_cateq,
            anio_ciclo=anio_operacion,
            tipo_asistencia=tipo_final,
            detalle_evento=detalle_final,
            fecha_registro=fecha_registro,
        )
        if ya_registrado:
            duplicados += 1
            fecha_prev = _a_hora_peru(ya_registrado.fecha_hora)
            motivo = f"Ya tenía asistencia en {tipo_final} ({detalle_final}) el {fecha_prev}."
            hist_no_asis.append({
                "id_usuario": usuario_actual.id_usuario,
                "codigo_servicio": cod_req,
                "identificador": alumno.dni,
                "nombre_alumno": nombre_alumno,
                "colegio_alumno": colegio_alumno,
                "tipo_asistencia": tipo_final,
                "detalle_evento": detalle_final,
                "resultado": "Duplicado",
                "motivo": motivo,
                "metodo_registro": metodo_final,
                "fue_offline": True,
                "fecha_hora": fecha_registro,
                "anio_ciclo": anio_operacion,
            })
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

        vistos_en_lote.add(clave_evento)
        detalle_idx = len(detalles)
        detalles.append({
            "identificador": alumno.dni,
            "alumno": nombre_alumno,
            "resultado": "registrado",
            "estado": estado_asis,
        })
        cola_validos.append({
            "idx": detalle_idx,
            "dni": alumno.dni,
            "alumno": nombre_alumno,
            "tipo": tipo_final,
            "detalle": detalle_final,
            "asis": {
                "id_cateq": alumno.id_cateq,
                "id_usuario": usuario_actual.id_usuario,
                "tipo_asistencia": tipo_final,
                "detalle_evento": detalle_final,
                "estado": estado_asis,
                "metodo_registro": metodo_final,
                "fecha_hora": fecha_registro,
                "anio_ciclo": anio_operacion,
            },
            "hist": {
                "id_usuario": usuario_actual.id_usuario,
                "codigo_servicio": cod_req,
                "identificador": alumno.dni,
                "nombre_alumno": nombre_alumno,
                "colegio_alumno": colegio_alumno,
                "tipo_asistencia": tipo_final,
                "detalle_evento": detalle_final,
                "resultado": estado_asis,
                "motivo": "Sincronizado desde modo offline.",
                "metodo_registro": metodo_final,
                "fue_offline": True,
                "fecha_hora": fecha_registro,
                "anio_ciclo": anio_operacion,
            },
        })
        registrados += 1

    # Ruta rápida: un solo commit para todo el lote
    for h_kw in hist_no_asis:
        _guardar_historial(db, hacer_commit=False, **h_kw)
    for item in cola_validos:
        db.add(models.Asistencia(**item["asis"]))
        _guardar_historial(db, hacer_commit=False, **item["hist"])

    try:
        db.commit()
    except IntegrityError:
        # Si hubo un escaneo simultáneo contra el índice UNIQUE, aislar solo el duplicado
        db.rollback()
        if hist_no_asis:
            for h_kw in hist_no_asis:
                _guardar_historial(db, hacer_commit=False, **h_kw)
            db.commit()
        for item in cola_validos:
            try:
                db.add(models.Asistencia(**item["asis"]))
                _guardar_historial(db, hacer_commit=False, **item["hist"])
                db.commit()
            except IntegrityError:
                db.rollback()
                registrados -= 1
                duplicados += 1
                motivo_race = (
                    f"Duplicado simultáneo detectado en {item['tipo']} ({item['detalle']})."
                )
                detalles[item["idx"]] = {
                    "identificador": item["dni"],
                    "alumno": item["alumno"],
                    "resultado": "duplicado",
                    "motivo": motivo_race,
                }
                h_dup = dict(item["hist"])
                h_dup["resultado"] = "Duplicado"
                h_dup["motivo"] = motivo_race
                _guardar_historial(db, hacer_commit=True, **h_dup)

    return {
        "total_recibidos": len(items),
        "registrados": registrados,
        "duplicados": duplicados,
        "rechazados": rechazados,
        "detalles": detalles,
    }