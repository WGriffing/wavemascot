"""El atajo de teclado para ir a la sesión que avisó (Ctrl+Alt+J; se cambia con "atajo" en config.json).

El hook anota en ~/.wavemascot/sin_ver/<sesión>.json cada sesión que termina o pide algo sin que la estés mirando
(se avise o no); la isla las muestra como "sin leer". El atajo va a la más reciente y la
da por vista: apretarlo de nuevo sigue con la anterior. También se da por vista al ir con un clic, al abrir su pestaña o al escribirle.

Windows avisa solo de esa combinación (RegisterHotKey): no se mira ninguna otra tecla."""

from __future__ import annotations

import ctypes
import json
import os
import re
import threading
import time
from pathlib import Path

import mascota as m
import terminal

SIN_VER = m.CONFIG_DIR / "sin_ver"
VENCE = 7 * 86400
SIN_LISTA = 12 * 3600  # si la isla no la tiene en su lista, se olvida antes
MODIFICADORES = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}
WM_HOTKEY, WM_QUIT, SIN_REPETIR = 0x0312, 0x0012, 0x4000


def leer(texto: str) -> tuple[int, int] | None:
    """"Ctrl+Alt+J" -> (modificadores, tecla) como los pide Windows; None si no se entiende."""
    *mods, tecla = [p.strip().lower() for p in (texto or "").split("+")]
    if not mods or any(x not in MODIFICADORES for x in mods):
        return None
    if re.fullmatch(r"[a-z0-9]", tecla):
        codigo = ord(tecla.upper())
    elif re.fullmatch(r"f([1-9]|1\d|2[0-4])", tecla):
        codigo = 0x6F + int(tecla[1:])
    else:
        return None
    return sum({MODIFICADORES[x] for x in mods}), codigo


# --- las sesiones que avisaron ----------------------------------------------------------

def _archivo(sesion: str) -> Path | None:
    limpia = re.sub(r"[^\w-]", "", str(sesion or ""))
    return SIN_VER / f"{limpia}.json" if limpia else None


def anotar(sesion: str, ventana: int, chat: str, enlace: str = "", permiso: bool = False) -> None:
    archivo = _archivo(sesion)
    if not archivo:
        return
    try:
        SIN_VER.mkdir(parents=True, exist_ok=True)
        temporal = archivo.with_name(f"{archivo.stem}.{os.getpid()}.tmp")
        temporal.write_text(json.dumps({"ventana": int(ventana or 0), "chat": chat, "enlace": enlace, "permiso": permiso,
                                        "cuando": time.time()}), encoding="utf-8")
        os.replace(temporal, archivo)
    except OSError as e:
        m.log(f"[atajo] no se pudo anotar el aviso: {e}")


def vista(sesion: str) -> None:
    archivo = _archivo(sesion)
    try:
        if archivo:
            archivo.unlink(missing_ok=True)
    except OSError:
        pass


def sin_ver() -> dict[str, dict]:
    """{sesión: lo anotado} de las que terminaron o piden algo y todavía no miraste."""
    salida = {}
    for archivo in SIN_VER.glob("*.json"):
        try:
            datos = json.loads(archivo.read_text(encoding="utf-8"))
            datos = {"sesion": archivo.stem, "ventana": int(datos["ventana"]), "chat": str(datos["chat"]),
                     "enlace": str(datos.get("enlace") or ""), "permiso": bool(datos.get("permiso")),
                     "cuando": float(datos["cuando"])}
        except FileNotFoundError:
            continue
        except (OSError, ValueError, KeyError, TypeError):
            vista(archivo.stem)
            continue
        if time.time() - datos["cuando"] < VENCE:
            salida[archivo.stem] = datos
        else:
            vista(archivo.stem)
    return salida


def marcar(sesiones: list[dict], cerradas=frozenset()) -> None:
    """Le pone "sin_ver" a cada sesión de la isla y deja esas primero. La que se está mirando (se haya llegado
    como se haya llegado) queda vista. Las de `cerradas` se olvidan: ya no hay a dónde ir."""
    notas = sin_ver()
    for s in sesiones:
        nota = notas.pop(s["id"], None)
        titulo = s.get("titulo") or (nota or {}).get("chat") or ""
        if nota and titulo and terminal.mirando(s.get("ventana") or nota["ventana"], titulo):
            vista(s["id"])
            nota = None
        # Si volvió a trabajar sola no hay nada que mirar todavía, salvo que esté frenada en un permiso.
        s["sin_ver"] = bool(nota) and (nota["permiso"] or not s["trabajando"])
    for sesion, nota in notas.items():  # ya no está en la lista
        if sesion in cerradas or time.time() - nota["cuando"] > SIN_LISTA:
            vista(sesion)
    sesiones.sort(key=lambda s: not s["sin_ver"])


def siguiente() -> dict | None:
    """La que avisó último y todavía no se vio (queda como vista). La que ya se está mirando se saltea."""
    for datos in sorted(sin_ver().values(), key=lambda d: -d["cuando"]):
        vista(datos["sesion"])
        if not (datos["chat"] and terminal.mirando(datos["ventana"], datos["chat"])):
            return datos
    return None


def ir_a_la_siguiente() -> None:
    datos = siguiente()
    if not datos:
        m.log("[atajo] no hay ninguna sesión sin ver")
        return
    ok = terminal.ir(datos["ventana"], datos["chat"], datos["enlace"])
    m.log(f"[atajo] a {datos['chat'] or datos['sesion']}{'' if ok else ': no se pudo'}")


# --- la combinación de teclas -------------------------------------------------------------

class Atajo:
    """La registra en un hilo propio, que duerme hasta que Windows avisa. al_apretar corre en ese hilo."""

    def __init__(self, al_apretar):
        self.al_apretar = al_apretar
        self.texto = ""
        self.hilo: threading.Thread | None = None
        self.ident = 0

    def usar(self, texto: str) -> None:
        if os.name != "nt" or texto == self.texto:
            return
        self.soltar()
        self.texto = texto
        teclas = leer(texto)
        if teclas:
            listo = threading.Event()
            self.hilo = threading.Thread(target=self._escuchar, args=(texto, *teclas, listo), daemon=True)
            self.hilo.start()
            listo.wait(2)

    def soltar(self) -> None:
        if self.hilo and self.hilo.is_alive():
            ctypes.windll.user32.PostThreadMessageW(self.ident, WM_QUIT, 0, 0)
            self.hilo.join(2)
        self.hilo, self.texto = None, ""

    def _escuchar(self, texto: str, modificadores: int, tecla: int, listo: threading.Event) -> None:
        from ctypes import wintypes

        u32, mensaje = ctypes.WinDLL("user32", use_last_error=True), wintypes.MSG()
        self.ident = ctypes.windll.kernel32.GetCurrentThreadId()
        u32.PeekMessageW(ctypes.byref(mensaje), None, 0, 0, 0)  # crea la cola de mensajes del hilo
        registrada = u32.RegisterHotKey(None, 1, modificadores | SIN_REPETIR, tecla)
        m.log(f"[atajo] {texto} " + ("listo" if registrada else f"no se pudo usar: lo tiene otro programa "
                                     f"(error {ctypes.get_last_error()})"))
        listo.set()
        if not registrada:
            return
        while u32.GetMessageW(ctypes.byref(mensaje), None, 0, 0) > 0:
            if mensaje.message == WM_HOTKEY:
                self.al_apretar()
        u32.UnregisterHotKey(None, 1)
