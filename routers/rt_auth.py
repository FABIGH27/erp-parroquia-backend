import secrets
from datetime import datetime, timedelta
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
import models
import security
from database import get_db
from routers.rt_deps import (
    MODULOS_TEMPORALES_VALIDOS,
    ROLES_OFICIALES,
    _a_hora_peru,
    calcular_permisos_efectivos,
    nivel_de_rol,
    normalizar_rol,
    obtener_usuario_actual,
    parsear_modulos_csv,
    requerir_admin,
    requerir_solo_admin,
)

router = APIRouter()


class LoginAdminRequest(BaseModel):
    dni: str
    password: str


class ClaveTemporalCreateReq(BaseModel):
    duracion: str
    modulos_permitidos: List[str] = ["directorio", "asistencias"]
    solo_lectura: bool = True


class ClaveTemporalValidarReq(BaseModel):
    codigo: str


class UsuarioCreateReq(BaseModel):
    dni: str
    nombre: str
    password: str
    rol: str


class UsuarioEstadoReq(BaseModel):
    activo: bool


class UsuarioRolReq(BaseModel):
    rol: str


class UsuarioPasswordReq(BaseModel):
    password: str


def _obtener_o_crear_rol_oficial(db: Session, nombre_rol_input: str) -> tuple[models.Rol, str, int]:
    rol_norm = normalizar_rol(nombre_rol_input)
    if rol_norm not in ROLES_OFICIALES:
        opciones = ", ".join(nombre for nombre, _ in ROLES_OFICIALES.values())
        raise HTTPException(
            status_code=400,
            detail=f"Rol no válido. Opciones permitidas: {opciones}.",
        )
    nombre_canonico, nivel_canonico = ROLES_OFICIALES[rol_norm]
    rol_obj = db.query(models.Rol).filter(
        func.lower(models.Rol.nombre_rol) == nombre_canonico.lower()
    ).first()
    if not rol_obj:
        rol_obj = models.Rol(nombre_rol=nombre_canonico, nivel_acceso=nivel_canonico)
        db.add(rol_obj)
        db.commit()
        db.refresh(rol_obj)
    return rol_obj, rol_norm, nivel_canonico


def _validar_jerarquia_usuario(actor: models.Usuario, nivel_objetivo: int):
    actor_rol = normalizar_rol(actor.rol.nombre_rol if actor.rol else "")
    if actor_rol == "administrador":
        return
    # Coordinador solo puede gestionar roles operativos (Secretario, Tesorero, Catequista, Vocal)
    if nivel_objetivo < 3:
        raise HTTPException(
            status_code=403,
            detail="Solo un Administrador principal puede crear o modificar cuentas de Administrador o Coordinador.",
        )


def _hay_otro_admin_activo(db: Session, id_excluir: int) -> bool:
    cantidad = (
        db.query(func.count(models.Usuario.id_usuario))
        .join(models.Rol, models.Usuario.id_rol == models.Rol.id_rol)
        .filter(
            models.Usuario.estado == True,
            models.Usuario.id_usuario != id_excluir,
            func.lower(models.Rol.nombre_rol).in_(["administrador", "admin"]),
        )
        .scalar()
        or 0
    )
    return cantidad > 0


@router.get("/")
def estado_servidor():
    return {"mensaje": "El servidor FastAPI está corriendo y protegido con JWT"}


@router.post("/login")
def iniciar_sesion(form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    usuario = db.query(models.Usuario).filter(
        models.Usuario.dni == form_data.username.strip(),
        models.Usuario.estado == True,
    ).first()

    if not usuario or not security.verificar_password(form_data.password, usuario.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="DNI o contraseña incorrectos",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not usuario.rol:
        raise HTTPException(status_code=403, detail="Usuario sin rol asignado.")

    token = security.crear_token_acceso(data={
        "sub": usuario.dni,
        "id_rol": usuario.id_rol,
        "id_usuario": usuario.id_usuario,
        "rol": usuario.rol.nombre_rol,
    })
    return {"access_token": token, "token_type": "bearer", "rol": usuario.id_rol}


@router.post("/api/v1/admin/login")
def login_admin(datos: LoginAdminRequest, db: Session = Depends(get_db)):
    usuario = db.query(models.Usuario).filter(
        models.Usuario.dni == datos.dni.strip(),
        models.Usuario.estado == True,
    ).first()

    if not usuario:
        raise HTTPException(status_code=403, detail="Usuario no encontrado o inactivo.")

    if not usuario.rol:
        raise HTTPException(
            status_code=403,
            detail="Esta cuenta no tiene un rol asignado. Contacta al Administrador.",
        )

    es_valida = security.verificar_password(datos.password, usuario.password_hash)

    # Migración automática de claves antiguas en texto plano a bcrypt
    if not es_valida and usuario.password_hash == datos.password:
        usuario.password_hash = security.obtener_hash_password(datos.password)
        db.commit()
        es_valida = True

    if not es_valida:
        raise HTTPException(status_code=401, detail="Contraseña incorrecta.")

    rol_norm = normalizar_rol(usuario.rol.nombre_rol)
    nombre_rol = ROLES_OFICIALES[rol_norm][0] if rol_norm in ROLES_OFICIALES else usuario.rol.nombre_rol
    usuario.tmp_modulos = []
    usuario.tmp_solo_lectura = True
    permisos = calcular_permisos_efectivos(usuario)

    token = security.crear_token_acceso(data={
        "sub": usuario.dni,
        "id_rol": usuario.id_rol,
        "id_usuario": usuario.id_usuario,
        "rol": nombre_rol,
    })

    return {
        "mensaje": "Acceso concedido",
        "access_token": token,
        "token_type": "bearer",
        "id_usuario": usuario.id_usuario,
        "usuario": usuario.nombres,
        "rol": nombre_rol,
        "rol_clave": rol_norm,
        "nivel_acceso": nivel_de_rol(usuario),
        "permisos": permisos,
    }


@router.get("/api/v1/admin/mi-sesion", tags=["Seguridad y Accesos"])
def consultar_mi_sesion(usuario: models.Usuario = Depends(obtener_usuario_actual)):
    rol_norm = normalizar_rol(usuario.rol.nombre_rol if usuario.rol else "")
    return {
        "id_usuario": usuario.id_usuario,
        "usuario": usuario.nombres,
        "rol": usuario.rol.nombre_rol if usuario.rol else "",
        "rol_clave": rol_norm,
        "nivel_acceso": nivel_de_rol(usuario),
        "permisos": calcular_permisos_efectivos(usuario),
        "tmp_codigo": getattr(usuario, "tmp_codigo", None),
        "tmp_expirada": getattr(usuario, "tmp_expirada", False),
    }


@router.post("/api/v1/admin/claves-temporales", tags=["Seguridad y Accesos"])
def crear_clave_temporal(
    datos: ClaveTemporalCreateReq,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_admin),
):
    ahora = datetime.utcnow()
    if datos.duracion == "24h":
        expira = ahora + timedelta(hours=24)
    elif datos.duracion == "48h":
        expira = ahora + timedelta(hours=48)
    elif datos.duracion == "7d":
        expira = ahora + timedelta(days=7)
    elif datos.duracion == "indeterminado":
        expira = None
    else:
        raise HTTPException(status_code=400, detail="Duración no válida.")

    modulos_limpios = sorted({
        m.strip().lower()
        for m in datos.modulos_permitidos
        if m.strip().lower() in MODULOS_TEMPORALES_VALIDOS
    })
    if not modulos_limpios:
        raise HTTPException(
            status_code=400,
            detail=(
                "Selecciona al menos un módulo operativo válido: "
                + ", ".join(sorted(MODULOS_TEMPORALES_VALIDOS))
            ),
        )

    codigo_generado = f"TMP-{secrets.token_hex(3).upper()}"
    nueva_clave = models.ClaveTemporal(
        codigo=codigo_generado,
        modulos_permitidos=",".join(modulos_limpios),
        solo_lectura=bool(datos.solo_lectura),
        fecha_expiracion=expira,
        activa=True,
    )
    db.add(nueva_clave)
    db.commit()
    db.refresh(nueva_clave)

    return {
        "codigo": nueva_clave.codigo,
        "modulos_permitidos": modulos_limpios,
        "solo_lectura": nueva_clave.solo_lectura,
        "expira": _a_hora_peru(nueva_clave.fecha_expiracion) if nueva_clave.fecha_expiracion else "Indeterminado",
    }


@router.get("/api/v1/admin/claves-temporales", tags=["Seguridad y Accesos"])
def listar_claves_temporales(
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_admin),
):
    claves = db.query(models.ClaveTemporal).order_by(models.ClaveTemporal.id_clave.desc()).all()
    ahora = datetime.utcnow()
    resultado = []
    for c in claves:
        vigente = c.activa and (c.fecha_expiracion is None or c.fecha_expiracion > ahora)
        mods = parsear_modulos_csv(c.modulos_permitidos)
        resultado.append({
            "ID": c.id_clave,
            "Código": c.codigo,
            "Módulos": ", ".join(mods) if mods else "-",
            "Modo": "Solo lectura" if c.solo_lectura else "Lectura y registro",
            "Expira (Perú)": _a_hora_peru(c.fecha_expiracion) if c.fecha_expiracion else "Indeterminado",
            "Estado": "Activa" if vigente else "Inactiva / Vencida",
        })
    return resultado


@router.put("/api/v1/admin/claves-temporales/{id_clave}/revocar", tags=["Seguridad y Accesos"])
def revocar_clave_temporal(
    id_clave: int,
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_admin),
):
    clave = db.query(models.ClaveTemporal).filter(models.ClaveTemporal.id_clave == id_clave).first()
    if not clave:
        raise HTTPException(status_code=404, detail="Clave no encontrada.")
    clave.activa = False
    db.commit()
    return {"mensaje": "Clave revocada correctamente."}


@router.post("/api/v1/admin/validar-clave-temporal", tags=["Seguridad y Accesos"])
def validar_clave_temporal(
    datos: ClaveTemporalValidarReq,
    db: Session = Depends(get_db),
    usuario: models.Usuario = Depends(obtener_usuario_actual),
):
    clave = db.query(models.ClaveTemporal).filter(
        models.ClaveTemporal.codigo == datos.codigo.strip().upper(),
        models.ClaveTemporal.activa == True,
    ).first()

    if not clave:
        raise HTTPException(status_code=401, detail="Clave inválida o revocada.")

    if clave.fecha_expiracion is not None and clave.fecha_expiracion <= datetime.utcnow():
        raise HTTPException(status_code=401, detail="Esta clave temporal ya expiró.")

    modulos = parsear_modulos_csv(clave.modulos_permitidos)
    if not modulos:
        raise HTTPException(status_code=400, detail="Esta clave no tiene módulos asignados.")

    solo_lectura = bool(clave.solo_lectura)
    usuario.tmp_codigo = clave.codigo
    usuario.tmp_modulos = modulos
    usuario.tmp_solo_lectura = solo_lectura
    permisos_merged = calcular_permisos_efectivos(usuario)

    nombre_rol = usuario.rol.nombre_rol if usuario.rol else ""
    nuevo_token = security.crear_token_acceso(data={
        "sub": usuario.dni,
        "id_rol": usuario.id_rol,
        "id_usuario": usuario.id_usuario,
        "rol": nombre_rol,
        "tmp_codigo": clave.codigo,
        "tmp_modulos": modulos,
        "tmp_solo_lectura": solo_lectura,
    })

    modo_txt = "solo lectura" if solo_lectura else "lectura y registro"
    return {
        "valida": True,
        "mensaje": f"Acceso temporal ({modo_txt}) habilitado para: {', '.join(modulos)}.",
        "access_token": nuevo_token,
        "tmp_codigo": clave.codigo,
        "tmp_modulos": modulos,
        "tmp_solo_lectura": solo_lectura,
        "tmp_expira_peru": _a_hora_peru(clave.fecha_expiracion) if clave.fecha_expiracion else "Indeterminado",
        "permisos": permisos_merged,
    }


@router.post("/api/v1/admin/usuarios", tags=["Seguridad y Accesos"])
def crear_usuario(
    datos: UsuarioCreateReq,
    db: Session = Depends(get_db),
    actor: models.Usuario = Depends(requerir_admin),
):
    dni_limpio = datos.dni.strip()
    if len(dni_limpio) != 8 or not dni_limpio.isdigit():
        raise HTTPException(status_code=400, detail="El DNI debe tener exactamente 8 dígitos numéricos.")
    if len(datos.password.strip()) < 6:
        raise HTTPException(status_code=400, detail="La contraseña debe tener al menos 6 caracteres.")
    if not datos.nombre.strip():
        raise HTTPException(status_code=400, detail="Ingresa el nombre completo.")

    existe = db.query(models.Usuario).filter(models.Usuario.dni == dni_limpio).first()
    if existe:
        raise HTTPException(status_code=400, detail="Ya existe un usuario registrado con ese DNI.")

    rol_obj, _, nivel_obj = _obtener_o_crear_rol_oficial(db, datos.rol)
    _validar_jerarquia_usuario(actor, nivel_obj)

    nuevo_usuario = models.Usuario(
        id_rol=rol_obj.id_rol,
        dni=dni_limpio,
        nombres=datos.nombre.strip(),
        password_hash=security.obtener_hash_password(datos.password.strip()),
        estado=True,
    )
    db.add(nuevo_usuario)
    db.commit()
    db.refresh(nuevo_usuario)
    return {
        "mensaje": "Usuario creado exitosamente",
        "id_usuario": nuevo_usuario.id_usuario,
        "dni": nuevo_usuario.dni,
        "rol": rol_obj.nombre_rol,
    }


@router.get("/api/v1/admin/usuarios", tags=["Seguridad y Accesos"])
def listar_usuarios(
    db: Session = Depends(get_db),
    _: models.Usuario = Depends(requerir_admin),
):
    usuarios = db.query(models.Usuario).all()
    usuarios.sort(key=lambda u: (nivel_de_rol(u), u.nombres.lower()))
    return [
        {
            "ID": u.id_usuario,
            "DNI": u.dni,
            "Nombre": u.nombres,
            "Rol": u.rol.nombre_rol if u.rol else f"Rol {u.id_rol}",
            "Nivel": nivel_de_rol(u),
            "Estado": "Activo" if u.estado else "Inactivo",
        }
        for u in usuarios
    ]


@router.put("/api/v1/admin/usuarios/{id_usuario}/estado", tags=["Seguridad y Accesos"])
def cambiar_estado_usuario(
    id_usuario: int,
    datos: UsuarioEstadoReq,
    db: Session = Depends(get_db),
    actor: models.Usuario = Depends(requerir_admin),
):
    usuario = db.query(models.Usuario).filter(models.Usuario.id_usuario == id_usuario).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    _validar_jerarquia_usuario(actor, nivel_de_rol(usuario))

    if not datos.activo:
        if actor.id_usuario == id_usuario:
            raise HTTPException(status_code=400, detail="No puedes desactivar tu propia cuenta.")
        if normalizar_rol(usuario.rol.nombre_rol if usuario.rol else "") == "administrador":
            if not _hay_otro_admin_activo(db, id_usuario):
                raise HTTPException(status_code=400, detail="No puedes desactivar al último Administrador activo.")

    usuario.estado = bool(datos.activo)
    db.commit()
    return {
        "mensaje": f"Usuario {'activado' if usuario.estado else 'desactivado'} correctamente.",
        "estado": "Activo" if usuario.estado else "Inactivo",
    }


@router.put("/api/v1/admin/usuarios/{id_usuario}/rol", tags=["Seguridad y Accesos"])
def cambiar_rol_usuario(
    id_usuario: int,
    datos: UsuarioRolReq,
    db: Session = Depends(get_db),
    actor: models.Usuario = Depends(requerir_admin),
):
    usuario = db.query(models.Usuario).filter(models.Usuario.id_usuario == id_usuario).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    rol_obj, rol_norm_nuevo, nivel_nuevo = _obtener_o_crear_rol_oficial(db, datos.rol)
    _validar_jerarquia_usuario(actor, nivel_de_rol(usuario))
    _validar_jerarquia_usuario(actor, nivel_nuevo)

    rol_norm_actual = normalizar_rol(usuario.rol.nombre_rol if usuario.rol else "")
    if actor.id_usuario == id_usuario and rol_norm_actual == "administrador" and rol_norm_nuevo != "administrador":
        raise HTTPException(status_code=400, detail="No puedes degradar tu propia cuenta de Administrador.")
    if rol_norm_actual == "administrador" and rol_norm_nuevo != "administrador":
        if not _hay_otro_admin_activo(db, id_usuario):
            raise HTTPException(status_code=400, detail="Debe permanecer al menos un Administrador activo.")

    usuario.id_rol = rol_obj.id_rol
    db.commit()
    return {"mensaje": f"Rol actualizado a {rol_obj.nombre_rol}.", "rol": rol_obj.nombre_rol}


@router.put("/api/v1/admin/usuarios/{id_usuario}/password", tags=["Seguridad y Accesos"])
def resetear_password_usuario(
    id_usuario: int,
    datos: UsuarioPasswordReq,
    db: Session = Depends(get_db),
    actor: models.Usuario = Depends(requerir_admin),
):
    if len(datos.password.strip()) < 6:
        raise HTTPException(status_code=400, detail="La nueva contraseña debe tener al menos 6 caracteres.")

    usuario = db.query(models.Usuario).filter(models.Usuario.id_usuario == id_usuario).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    _validar_jerarquia_usuario(actor, nivel_de_rol(usuario))
    usuario.password_hash = security.obtener_hash_password(datos.password.strip())
    db.commit()
    return {"mensaje": "Contraseña actualizada correctamente."}


@router.delete("/api/v1/admin/usuarios/{id_usuario}", tags=["Seguridad y Accesos"])
def eliminar_usuario(
    id_usuario: int,
    db: Session = Depends(get_db),
    usuario_actual: models.Usuario = Depends(requerir_solo_admin),
):
    if usuario_actual.id_usuario == id_usuario:
        raise HTTPException(status_code=400, detail="No puedes eliminar tu propia cuenta.")
    usuario = db.query(models.Usuario).filter(models.Usuario.id_usuario == id_usuario).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    if normalizar_rol(usuario.rol.nombre_rol if usuario.rol else "") == "administrador":
        if not _hay_otro_admin_activo(db, id_usuario):
            raise HTTPException(status_code=400, detail="No puedes eliminar al último Administrador activo.")

    try:
        db.delete(usuario)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                "Este usuario ya tiene asistencias, pagos o expedientes registrados. "
                "Para preservar la auditoría, desactívalo en lugar de eliminarlo."
            ),
        )
    return {"mensaje": "Usuario eliminado correctamente."}