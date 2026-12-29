"""Las pestañas de Windows Terminal: ir a la de una sesión, y saber si es la que se está mirando.

Todas las ventanas de Windows Terminal son de un mismo proceso y cada una tiene muchas pestañas: con la ventana
que anotó el hook no alcanza. Pero Claude Code le pone a su pestaña el título del chat (con un símbolo adelante
que va cambiando), así que se la busca por ese título, en todas las ventanas. Las pestañas de atrás solo se ven
por UI Automation, que se usa por COM con ctypes: sin dependencias, y sin los 1,5 s que tarda PowerShell.
"""

from __future__ import annotations

import ctypes
import re
import threading
import time
import uuid

import ventanas

CLASE = "CASCADIA_HOSTING_WINDOW_CLASS"
_pendiente: threading.Thread | None = None


def limpio(titulo: str) -> str:
    """Sin el símbolo de adelante ("✳ Arreglar el login" -> "Arreglar el login")."""
    return " ".join(re.sub(r"^[\W_]+", "", titulo or "").split())


def mismo(a: str, b: str) -> bool:
    return bool(limpio(a)) and limpio(a).casefold() == limpio(b).casefold()


def _texto(hwnd: int) -> str:
    texto = ctypes.create_unicode_buffer(512)
    ventanas.u32.GetWindowTextW(hwnd, texto, 512)
    return texto.value


def es_terminal(hwnd: int) -> bool:
    if not ventanas.ES_WINDOWS or not hwnd:
        return False
    clase = ctypes.create_unicode_buffer(64)
    ventanas.u32.GetClassNameW(hwnd, clase, 64)
    return clase.value == CLASE


def abiertas() -> dict[int, str]:
    """Las ventanas de Windows Terminal -> el título de la pestaña que muestra cada una."""
    if not ventanas.ES_WINDOWS:
        return {}
    return {hwnd: _texto(hwnd) for hwnd, _ in ventanas.ventanas_principales() if es_terminal(hwnd)}


def alguna() -> int:
    """Una ventana de Windows Terminal (0 si no hay): para poder saltar a sesiones sin ventana anotada."""
    return next(iter(abiertas()), 0)


def mirando(hwnd: int, titulo: str) -> bool:
    """¿Se está mirando esa sesión? En Windows Terminal, solo si la pestaña de adelante es la suya."""
    activa = ventanas.ventana_activa()
    if titulo and es_terminal(activa) and (not hwnd or es_terminal(hwnd)):
        return mismo(_texto(activa), titulo)
    return ventanas.tiene_el_foco(hwnd)


def al_frente() -> str:
    """Para el registro: qué pestaña estaba adelante cuando salió un aviso (así se ve si tendría que haberse callado)."""
    activa = ventanas.ventana_activa()
    return f" pestaña al frente={_texto(activa)!r}" if es_terminal(activa) else ""


class _VARIANT(ctypes.Structure):
    _fields_ = [("tipo", ctypes.c_ushort), ("reservado", ctypes.c_ushort * 3), ("valor", ctypes.c_longlong),
                ("resto", ctypes.c_void_p)]


class _Automatizacion:
    """Lo justo de UI Automation. Los números son el lugar de cada método en su interfaz
    (UIAutomationClient.h); ese orden es parte del contrato de COM y no cambia."""

    P, INT = ctypes.c_void_p, ctypes.c_int
    NOMBRE, TIPO, PESTANA, SELECCION = 30005, 30003, 50019, 10010  # ids de propiedades, controles y patrones
    DESCENDIENTES = 4

    def __enter__(self):
        self.ole, self.aut = ctypes.WinDLL("ole32"), ctypes.WinDLL("oleaut32")
        self.aut.SysFreeString.argtypes = (self.P,)
        self.ole.CoCreateInstance.argtypes = (self.P, self.P, ctypes.c_uint, self.P, self.P)
        self.objetos: list[ctypes.c_void_p] = []
        self.iniciado = self.ole.CoInitializeEx(None, 0) >= 0
        try:
            self.uia = self.P()
            if self.ole.CoCreateInstance(self.guid("ff48dba4-60ef-4201-aa87-54103eef594e"), None, 1,
                                         self.guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee"), ctypes.byref(self.uia)) < 0:
                raise OSError("UI Automation no está")
            self.objetos.append(self.uia)
            self.es_pestana = self.pedir(self.uia, 23, (self.INT, _VARIANT), self.TIPO,  # CreatePropertyCondition
                                         _VARIANT(3, (ctypes.c_ushort * 3)(), self.PESTANA, None))
            self.con_nombre = self.pedir(self.uia, 20, ())                               # CreateCacheRequest
            self.llamar(self.con_nombre, 3, (self.INT,), self.NOMBRE)                    # AddProperty
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        for objeto in reversed(self.objetos):
            self.metodo(objeto, 2, (), ctypes.c_ulong)(objeto)  # Release
        self.objetos.clear()
        if self.iniciado:
            self.ole.CoUninitialize()

    @staticmethod
    def guid(texto: str):
        return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(texto).bytes_le)

    def metodo(self, objeto, lugar: int, tipos: tuple, devuelve=ctypes.c_long):
        tabla = ctypes.cast(ctypes.cast(objeto, ctypes.POINTER(self.P))[0], ctypes.POINTER(self.P))
        return ctypes.WINFUNCTYPE(devuelve, self.P, *tipos)(tabla[lugar])

    def llamar(self, objeto, lugar: int, tipos: tuple, *valores) -> None:
        resultado = self.metodo(objeto, lugar, tipos)(objeto, *valores)
        if resultado < 0:
            raise OSError(f"UI Automation: 0x{resultado & 0xFFFFFFFF:08x}")

    def pedir(self, objeto, lugar: int, tipos: tuple, *valores):
        """Un método que devuelve otro objeto (se suelta al salir)."""
        nuevo = self.P()
        self.llamar(objeto, lugar, (*tipos, self.P), *valores, ctypes.byref(nuevo))
        if not nuevo.value:
            raise OSError("UI Automation: vacío")
        self.objetos.append(nuevo)
        return nuevo

    def pestanas(self, hwnd: int) -> list[tuple[str, ctypes.c_void_p]]:
        """(título, elemento) de cada pestaña. Los títulos llegan todos juntos, en una sola consulta."""
        ventana = self.pedir(self.uia, 6, (self.P,), hwnd)                               # ElementFromHandle
        lista = self.pedir(ventana, 8, (self.INT, self.P, self.P), self.DESCENDIENTES,   # FindAllBuildCache
                           self.es_pestana, self.con_nombre)
        cuantas, salida = self.INT(), []
        self.llamar(lista, 3, (self.P,), ctypes.byref(cuantas))                          # Length
        for i in range(cuantas.value):
            elemento, texto = self.pedir(lista, 4, (self.INT,), i), self.P()             # GetElement
            self.llamar(elemento, 55, (self.P,), ctypes.byref(texto))                    # CachedName
            salida.append((ctypes.wstring_at(texto.value) if texto.value else "", elemento))
            self.aut.SysFreeString(texto)
        return salida

    def elegir(self, elemento) -> None:
        self.llamar(self.pedir(elemento, 16, (self.INT,), self.SELECCION), 3, ())        # GetCurrentPattern, Select


def elegir_pestana(hwnd: int, titulo: str, solo_mirar: bool = False) -> int:
    """Busca la pestaña en todas las ventanas (primero en la que anotó el hook) y la deja elegida; devuelve su
    ventana, o 0 si no está. solo_mirar: la busca sin cambiar de pestaña."""
    try:
        with _Automatizacion() as uia:
            for ventana in sorted(abiertas(), key=lambda v: v != hwnd):
                try:
                    for texto, elemento in uia.pestanas(ventana):
                        if mismo(texto, titulo):
                            if not solo_mirar:
                                uia.elegir(elemento)
                            return ventana
                except OSError:  # se cerró justo esa ventana
                    continue
    except (OSError, AttributeError):
        pass
    return 0


def ir(hwnd: int, titulo: str = "", enlace: str = "") -> bool:
    """Trae al frente la sesión: su ventana y, en Windows Terminal, su pestaña. Si hay que buscarla entre las
    de atrás lo hace en otro hilo (no traba la isla) y devuelve True: está en camino.
    enlace: el chat en la app de Claude o en VS Code, que lo abren solos (ventanas.ir_al_chat)."""
    global _pendiente
    visibles = abiertas() if limpio(titulo) and not enlace else {}
    if not visibles or (hwnd and not es_terminal(hwnd)):  # otra terminal, un editor, macOS...
        return ventanas.ir_al_chat(hwnd, enlace)
    a_la_vista = [v for v, texto in visibles.items() if mismo(texto, titulo)]
    if a_la_vista:
        return ventanas.enfocar(hwnd if hwnd in a_la_vista else a_la_vista[0])

    def buscar() -> None:
        import mascota  # (acá adentro: mascota importa este módulo)
        empezo = time.monotonic()
        encontrada = elegir_pestana(hwnd, titulo)
        al_frente = ventanas.enfocar(encontrada or hwnd)
        mascota.log(f"[terminal] pestaña {'encontrada' if encontrada else 'no encontrada'} ({encontrada or hwnd}) en "
                    f"{time.monotonic() - empezo:.1f} s, ventana {'al frente' if al_frente else 'sin foco'}")

    _pendiente = threading.Thread(target=buscar, daemon=True)
    _pendiente.start()
    return True


def esperar(segundos: float = 10) -> None:
    """Antes de cerrar el proceso: que termine el salto que esté en camino."""
    if _pendiente:
        _pendiente.join(segundos)
