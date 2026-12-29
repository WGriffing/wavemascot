"""Las sesiones de Claude Code que corren adentro de WSL, vistas desde WaveMascot en Windows.

El instalador conecta cada distribución (instalador.py wsl): agrega los hooks a su settings.json y anota en
~/.wavemascot/wsl.json dónde está su carpeta .claude. Con eso la barra y la sección Uso leen también sus
transcripts, por \\\\wsl.localhost\\<distro>.

Dos cuidados:
- Abrir \\\\wsl.localhost\\<distro> prende la distribución: antes de leer siempre se mira si está corriendo.
- settings.json se lee y se escribe desde adentro de Linux: por la carpeta de red se perderían los permisos
  del archivo, y un enlace simbólico (los que guardan sus dotfiles en un repo) quedaría reemplazado.

Solo biblioteca estándar y sin importar nada de la app: lo usa también el desinstalador copiado suelto.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import time
from pathlib import Path

RUTA = re.compile(r"^[\\/]{2}wsl(?:\.localhost|\$)[\\/]([^\\/]+)(.*)$", re.IGNORECASE)
SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # sin esto pythonw abre una consola por llamada
INTERNAS = ("docker-desktop", "rancher-desktop", "podman-machine")  # distribuciones de otros programas


class ErrorWSL(Exception):
    pass


# --- rutas ---------------------------------------------------------------------------

def de_wsl(ruta: str) -> tuple[str, str] | None:
    """\\\\wsl.localhost\\Ubuntu\\home\\x -> ("Ubuntu", "/home/x")."""
    encontrado = RUTA.match(ruta)
    if not encontrado:
        return None
    return encontrado.group(1), (encontrado.group(2).replace("\\", "/") or "/")


def a_windows(distro: str, ruta: str) -> str:
    """("Ubuntu", "/home/x") -> \\\\wsl.localhost\\Ubuntu\\home\\x; /mnt/c/x -> C:\\x. Otra cosa queda igual."""
    disco = re.match(r"^/mnt/([a-zA-Z])(/.*)?$", ruta)
    if disco:
        return f"{disco.group(1).upper()}:" + (disco.group(2) or "/").replace("/", "\\")
    if not ruta.startswith("/") or ruta.startswith("//"):
        return ruta
    return f"\\\\wsl.localhost\\{distro}" + ruta.replace("/", "\\")


# --- qué distribuciones hay --------------------------------------------------------------

_prendidas: tuple[float, set[str]] = (float("-inf"), set())


def _listar(*opciones: str) -> list[str]:
    try:
        crudo = subprocess.run(["wsl.exe", "-l", "-q", *opciones], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=5, creationflags=SIN_VENTANA).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    texto = crudo.decode("utf-16-le", "ignore") if b"\x00" in crudo else crudo.decode("utf-8", "ignore")
    return [n for n in (linea.strip().strip("\x00\ufeff") for linea in texto.splitlines()) if n]


def prendidas(vida: float = 4.0) -> set[str]:
    """Las distribuciones que están corriendo (en minúsculas). Preguntar no prende ninguna y cuesta unos
    60 ms: la respuesta vale `vida` segundos."""
    global _prendidas
    if time.monotonic() - _prendidas[0] >= vida:
        _prendidas = (time.monotonic(), {n.lower() for n in _listar("--running")})
    return _prendidas[1]


def para_conectar() -> list[str]:
    """Las que están corriendo ahora, con su nombre tal cual, sin las internas de Docker y compañía."""
    return [n for n in _listar("--running") if not n.lower().startswith(INTERNAS)]


# --- las conectadas (~/.wavemascot/wsl.json) ------------------------------------------------

def archivo_conectadas() -> Path:
    return Path.home() / ".wavemascot" / "wsl.json"


def conectadas() -> dict[str, dict]:
    """distro -> lo que anotó el instalador ("claude": su carpeta .claude, como ruta de Linux, y lo que hace
    falta para desinstalar). Lo que no tenga la forma esperada se ignora."""
    try:
        datos = json.loads(archivo_conectadas().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {d: c for d, c in datos.items() if isinstance(c, dict) and str(c.get("claude") or "").startswith("/")
            } if isinstance(datos, dict) else {}


def guardar_conectadas(datos: dict[str, dict]) -> None:
    archivo = archivo_conectadas()
    if not datos:
        archivo.unlink(missing_ok=True)
        return
    archivo.parent.mkdir(parents=True, exist_ok=True)
    temporal = archivo.with_name(f"{archivo.name}.{os.getpid()}.tmp")
    temporal.write_text(json.dumps(datos, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporal, archivo)


def carpetas_projects() -> list[Path]:
    """Dónde están los transcripts de cada distribución conectada (esté prendida o no: ver se_puede_leer)."""
    if sys.platform != "win32":
        return []
    return [Path(a_windows(distro, c["claude"].rstrip("/") + "/projects")) for distro, c in conectadas().items()]


def es_wsl(ruta) -> bool:
    return de_wsl(str(ruta)) is not None


def se_puede_leer(ruta) -> bool:
    """False si la carpeta es de una distribución apagada: tocarla la prendería. Pregunta siempre de nuevo,
    así un `wsl --shutdown` de hace un momento no se deshace solo."""
    wsl = de_wsl(str(ruta))
    return wsl is None or wsl[0].lower() in prendidas(0)


# --- correr cosas adentro ---------------------------------------------------------------------

def comando(distro: str) -> list[str]:
    return ["wsl.exe", "-d", distro, "--exec", "sh", "-s"]


def correr(distro: str, guion: str, tiempo: float = 30) -> str:
    """Corre un guion de sh adentro de la distribución (la prende si hace falta) y devuelve lo que imprimió.
    El guion va por stdin: así no pasa por las comillas de la línea de comandos de Windows."""
    try:
        r = subprocess.run(comando(distro), input=guion.encode("utf-8"), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=tiempo, creationflags=SIN_VENTANA)
    except (OSError, subprocess.SubprocessError) as e:
        raise ErrorWSL(f"{distro}: {e}") from e
    if r.returncode != 0:
        crudo = r.stderr or r.stdout  # los errores del propio wsl.exe vienen en UTF-16
        texto = crudo.decode("utf-16-le" if b"\x00" in crudo else "utf-8", "replace").strip()
        raise ErrorWSL(f"{distro}: {texto or r.returncode}")
    return r.stdout.decode("utf-8")


def mirar(distro: str, programa: str) -> dict:
    """{"claude": su carpeta .claude, "existe": bool, "programa": cómo se ve `programa` (de Windows) desde ahí}."""
    salida = correr(distro, 'd="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"\n'
                            f"p=$(wslpath -u {shlex.quote(programa)}) || exit 1\n"
                            '[ -e "$p" ] || { echo "$p: not found" >&2; exit 1; }\n'
                            'printf "%s\\n" "$d" "$p"\n[ -d "$d" ] && echo si || echo no\n')
    claude, visto, existe = salida.splitlines()[:3]
    return {"claude": claude, "programa": visto, "existe": existe == "si"}


def leer_archivo(distro: str, ruta: str) -> str | None:
    """El contenido, o None si no existe."""
    salida = correr(distro, f"f={shlex.quote(ruta)}\n"
                            '[ -e "$f" ] || { echo no; exit 0; }\necho si\ncat "$f"\n')
    existe, _, texto = salida.partition("\n")
    return texto if existe == "si" else None


COPIAR = ('f=$(readlink -f "$f") || exit 1\nn="$f.bak-$(date +%Y%m%d-%H%M%S)"; c="$n"; i=2\n'
          'while [ -e "$c" ]; do c="$n-$i"; i=$((i+1)); done\n')


def escribir_archivo(distro: str, ruta: str, texto: str) -> str:
    """Reemplaza el archivo de forma atómica, con sus mismos permisos y siguiendo enlaces simbólicos. Si ya
    existía deja un backup al lado; devuelve su nombre ("" si el archivo es nuevo)."""
    marca = f"FIN_{secrets.token_hex(8)}"
    if not texto.endswith("\n"):
        texto += "\n"
    return correr(distro, f"set -e\nf={shlex.quote(ruta)}\nc=\n"
                          'mkdir -p "$(dirname "$f")"\n'
                          'if [ -e "$f" ]; then\n' + COPIAR + 'cp -p "$f" "$c"\nfi\n'
                          't="$f.$$.tmp"\ntrap \'rm -f "$t"\' EXIT\n'
                          'if [ -e "$f" ]; then cp -p "$f" "$t"; else (umask 077; : > "$t"); fi\n'
                          f"cat > \"$t\" <<'{marca}'\n{texto}{marca}\n"
                          'mv -f "$t" "$f"\nif [ -n "$c" ]; then basename "$c"; fi\n').strip()


def borrar_archivo(distro: str, ruta: str) -> str:
    """Borra el archivo dejando un backup al lado; devuelve el nombre del backup."""
    return correr(distro, f"set -e\nf={shlex.quote(ruta)}\n" + COPIAR + 'mv "$f" "$c"\nbasename "$c"\n').strip()
