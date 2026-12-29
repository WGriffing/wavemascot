"""Las pestañas de Windows Terminal: ir a la de una sesión, y saber si es la que se está mirando.

Todas las ventanas de Windows Terminal son de un mismo proceso y cada una tiene muchas pestañas: con la ventana
que anotó el hook no alcanza. Pero Claude Code le pone a su pestaña el título del chat (con un símbolo adelante
que va cambiando), así que se la busca por ese título, en todas las ventanas. Las pestañas de atrás solo se ven
por UI Automation, que se usa desde PowerShell para no sumar dependencias (tarda cerca de medio segundo).
"""

from __future__ import annotations

import base64
import ctypes
import os
import re
import subprocess
import threading
import time

import ventanas

CLASE = "CASCADIA_HOSTING_WINDOW_CLASS"
# Imprime la ventana de la pestaña elegida (nada si no está). Si hay dos con el mismo título, gana la de la
# ventana que anotó el hook. Con WAVEMASCOT_MIRAR=1 solo la busca, sin cambiar de pestaña.
GUION = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$ae = [Windows.Automation.AutomationElement]; $si = [Windows.Automation.SelectionItemPattern]
$deTerminal = New-Object Windows.Automation.PropertyCondition($ae::ClassNameProperty, 'CASCADIA_HOSTING_WINDOW_CLASS')
$esPestana = New-Object Windows.Automation.PropertyCondition($ae::ControlTypeProperty, [Windows.Automation.ControlType]::TabItem)
$elegida = $null; $donde = 0
foreach ($v in $ae::RootElement.FindAll([Windows.Automation.TreeScope]::Children, $deTerminal)) {
  $hwnd = $v.Current.NativeWindowHandle
  foreach ($p in $v.FindAll([Windows.Automation.TreeScope]::Descendants, $esPestana)) {
    if (($p.Current.Name -replace '^[^\p{L}\p{N}]+', '').Trim() -eq $env:WAVEMASCOT_TITULO) {
      if (-not $elegida -or ($hwnd -eq [int]$env:WAVEMASCOT_VENTANA -and $donde -ne $hwnd)) { $elegida = $p; $donde = $hwnd }
    }
  }
}
if ($elegida) {
  if ($env:WAVEMASCOT_MIRAR -ne '1') { $elegida.GetCurrentPattern($si::Pattern).Select() }
  $donde
}
"""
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


def elegir_pestana(hwnd: int, titulo: str, solo_mirar: bool = False) -> int:
    """Busca la pestaña en todas las ventanas y la deja elegida; devuelve su ventana (0 si no está)."""
    entorno = {**os.environ, "WAVEMASCOT_TITULO": limpio(titulo), "WAVEMASCOT_VENTANA": str(int(hwnd or 0)),
               "WAVEMASCOT_MIRAR": "1" if solo_mirar else ""}
    codificado = base64.b64encode(GUION.encode("utf-16-le")).decode()
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", codificado], env=entorno,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return int(r.stdout.decode("ascii", "ignore").strip() or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def ir(hwnd: int, titulo: str = "", enlace: str = "") -> bool:
    """Trae al frente la sesión: su ventana y, en Windows Terminal, su pestaña. Si hay que buscarla entre las
    de atrás lo hace en otro hilo (no traba la isla) y devuelve True: está en camino.
    enlace: el chat en la app de Claude o en VS Code, que lo abren solos (ventanas.ir_al_chat)."""
    global _pendiente
    if enlace:
        return ventanas.ir_al_chat(hwnd, enlace)
    visibles = abiertas() if limpio(titulo) else {}
    if not visibles or (hwnd and not es_terminal(hwnd)):  # otra terminal, un editor, macOS...
        return ventanas.enfocar(hwnd)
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
