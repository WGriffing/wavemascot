"""Las sesiones de WSL vistas desde Windows: python -m unittest discover tests

Los guiones que en la vida real corren adentro de una distribución se prueban de verdad, con el sh de esta compu y
una carpeta temporal como HOME. Nunca se toca una distribución ni un settings.json reales."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import estadisticas  # noqa: E402
import instalador  # noqa: E402
import seguimiento  # noqa: E402
import wsl  # noqa: E402

AJENOS = {"model": "opus", "nota": "ñ $HOME `x` 'y'",
          "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo \"listo\" >> ~/log.txt"}]}],
                    "SessionStart": [{"hooks": [{"type": "command", "command": "date"}]}]}}


class Rutas(unittest.TestCase):
    def test_ida_y_vuelta(self):
        unc = "\\\\wsl.localhost\\Ubuntu\\home\\yo\\app"
        self.assertEqual(wsl.a_windows("Ubuntu", "/home/yo/app"), unc)
        self.assertEqual(wsl.de_wsl(unc), ("Ubuntu", "/home/yo/app"))
        self.assertEqual(wsl.a_windows("Ubuntu", "/mnt/c/Users/yo"), "C:\\Users\\yo")
        self.assertEqual(wsl.a_windows("Ubuntu", "/mnt/cosas/x"), "\\\\wsl.localhost\\Ubuntu\\mnt\\cosas\\x")
        for igual in ("", "C:\\x", "//wsl$/Debian/srv", unc):
            self.assertEqual(wsl.a_windows("Ubuntu", igual), igual)

    def test_lista_de_distribuciones(self):
        crudo = "Ubuntu\r\ndocker-desktop\r\nDebian Vieja\r\n".encode("utf-16-le")
        with mock.patch.object(wsl.subprocess, "run", return_value=mock.Mock(stdout=crudo)):
            self.assertEqual(wsl.para_conectar(), ["Ubuntu", "Debian Vieja"])
            self.assertEqual(wsl.prendidas(0), {"ubuntu", "docker-desktop", "debian vieja"})
        with mock.patch.object(wsl.subprocess, "run", side_effect=FileNotFoundError):  # Windows sin WSL
            self.assertEqual(wsl.para_conectar(), [])


@unittest.skipUnless(os.name == "posix" and shutil.which("sh"), "corre los guiones con el sh de esta compu")
class Conectar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.raiz = Path(self.tmp.name).resolve()
        self.casa = self.raiz / "casa con espacio"
        self.claude = self.casa / ".claude"
        self.claude.mkdir(parents=True)
        self.settings = self.claude / "settings.json"
        self.destino = self.raiz / "Programs" / "WaveMascot"
        self.destino.mkdir(parents=True)
        (self.destino / "mascota.py").write_text("")
        herramientas = self.raiz / "bin"
        herramientas.mkdir()
        (herramientas / "wslpath").write_text('#!/bin/sh\nprintf "%s\\n" "$2"\n')
        (herramientas / "wslpath").chmod(0o755)
        self.parches = [
            mock.patch.dict(os.environ, {"HOME": str(self.casa), "PATH": f"{herramientas}{os.pathsep}{os.environ['PATH']}"}),
            mock.patch.object(wsl, "comando", lambda distro: ["sh", "-s"]),
            mock.patch.object(wsl, "archivo_conectadas", lambda: self.raiz / "wsl.json"),
            mock.patch.object(wsl, "para_conectar", lambda: ["Ubuntu"]),
        ]
        for p in self.parches:
            p.start()
        os.environ.pop("CLAUDE_CONFIG_DIR", None)

    def tearDown(self):
        for p in reversed(self.parches):
            p.stop()
        self.tmp.cleanup()

    def escribir(self, datos) -> None:
        self.settings.write_text(json.dumps(datos, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def leer(self) -> dict:
        return json.loads(self.settings.read_text(encoding="utf-8"))

    def backups(self) -> list[Path]:
        return sorted(self.claude.glob("settings.json.bak-*"))

    def nuestros(self) -> dict:
        return {e: [h for g in grupos for h in g["hooks"] if instalador.es_hook_de_wsl(h)]
                for e, grupos in self.leer()["hooks"].items()}

    def test_conecta_y_desconecta_sin_tocar_lo_tuyo(self):
        self.escribir(AJENOS)
        self.settings.chmod(0o600)
        original = self.settings.read_bytes()
        instalador.conectar_wsl("fuente", self.destino)
        for evento in instalador.HOOKS:
            self.assertEqual(len(self.nuestros()[evento]), 1, evento)
        self.assertEqual(self.leer()["hooks"]["Stop"][0], AJENOS["hooks"]["Stop"][0])
        self.assertEqual(self.leer()["nota"], AJENOS["nota"])
        self.assertEqual(self.settings.stat().st_mode & 0o777, 0o600)
        self.assertEqual([b.read_bytes() for b in self.backups()], [original])
        self.assertEqual(wsl.conectadas()["Ubuntu"]["claude"], str(self.claude))
        instalador.conectar_wsl("fuente", self.destino)  # otra vez: ni duplica ni vuelve a escribir
        self.assertEqual(len(self.nuestros()["Stop"]), 1)
        self.assertEqual(len(self.backups()), 1)
        instalador.desconectar_wsl(self.destino)
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertEqual(self.settings.stat().st_mode & 0o777, 0o600)
        self.assertEqual(wsl.conectadas(), {})
        self.assertEqual(list(self.claude.glob("*.tmp")), [])

    def test_settings_que_es_un_enlace_sigue_siendolo(self):
        real = self.raiz / "dotfiles" / "claude.json"
        real.parent.mkdir()
        real.write_text(json.dumps(AJENOS), encoding="utf-8")
        self.settings.symlink_to(real)
        instalador.conectar_wsl("fuente", self.destino)
        self.assertTrue(self.settings.is_symlink())
        self.assertIn("--wsl", real.read_text(encoding="utf-8"))

    def test_sin_settings_lo_crea_y_lo_borra(self):
        instalador.conectar_wsl("fuente", self.destino)
        self.assertEqual(set(self.leer()["hooks"]), set(instalador.HOOKS))
        instalador.desconectar_wsl(self.destino)
        self.assertFalse(self.settings.exists())

    def test_json_roto_o_sin_claude_no_se_toca(self):
        self.settings.write_text("{roto", encoding="utf-8")
        instalador.conectar_wsl("fuente", self.destino)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{roto")
        self.assertEqual((self.backups(), wsl.conectadas()), ([], {}))
        shutil.rmtree(self.claude)
        instalador.conectar_wsl("fuente", self.destino)
        self.assertFalse(self.claude.exists())

    def test_desconectar_solo_lo_de_esta_instalacion(self):
        self.escribir(AJENOS)
        instalador.conectar_wsl("fuente", self.destino)
        self.assertEqual(instalador.desconectar_wsl(self.raiz / "otra"), [])
        self.assertEqual(instalador.desconectar_wsl(self.destino, ["Debian"]), [])
        self.assertIn("Ubuntu", wsl.conectadas())

    def test_el_hook_pasa_el_evento_y_sin_programa_no_hace_nada(self):
        programa = self.raiz / "un programa.exe"
        programa.write_text('#!/bin/sh\ncat\nprintf "|%s" "$@"\n')
        programa.chmod(0o755)
        hook = instalador.comando_hook_wsl("Mi Distro", [str(programa), "C:/x y/mascota.py"], "listo")
        r = subprocess.run(["sh", "-c", hook], input=b"{}", capture_output=True)
        self.assertEqual((r.returncode, r.stdout), (0, b"{}|C:/x y/mascota.py|--estado|listo|--wsl|Mi Distro"))
        programa.unlink()
        r = subprocess.run(["sh", "-c", hook], input=b"{}", capture_output=True)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))


class Lectura(unittest.TestCase):
    """La barra y Uso con dos carpetas; una hace de WSL (prendida o apagada)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        raiz = Path(self.tmp.name)
        self.local, self.linux = raiz / "local", raiz / "linux"
        self.ahora = time.time()
        for carpeta, sesion in ((self.local, "a"), (self.linux, "b")):
            (carpeta / "p").mkdir(parents=True)
            self.linea(carpeta / "p" / f"{sesion}.jsonl", "m1")
        self.prendida = True
        self.lecturas = 0

        def se_puede(ruta):
            self.lecturas += str(ruta) == str(self.linux)
            return self.prendida or str(ruta) != str(self.linux)

        self.parches = [mock.patch.object(wsl, "carpetas_projects", lambda: [self.linux]),
                        mock.patch.object(seguimiento, "carpeta_claude", lambda: raiz / "nada"),
                        mock.patch.object(wsl, "es_wsl", lambda ruta: str(ruta).startswith(str(self.linux))),
                        mock.patch.object(wsl, "se_puede_leer", se_puede)]
        for p in self.parches:
            p.start()
        self.carpetas = lambda: [self.local, self.linux]

    def tearDown(self):
        for p in reversed(self.parches):
            p.stop()
        self.tmp.cleanup()

    def linea(self, ruta: Path, ident: str) -> None:
        hora = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.ahora - 5))
        with ruta.open("a", encoding="utf-8") as f:
            for d in ({"type": "user", "timestamp": hora, "cwd": "/home/yo/app", "message": {"content": "hola"}},
                      {"type": "assistant", "timestamp": hora, "message": {
                          "id": ident, "model": "claude-opus-5-5", "content": [],
                          "usage": {"input_tokens": 10, "output_tokens": 5}}}):
                f.write(json.dumps(d) + "\n")

    def monitor(self) -> seguimiento.Monitor:
        monitor = seguimiento.Monitor()
        monitor.carpetas = self.carpetas
        return monitor

    def test_sin_carpeta_se_suman_las_de_wsl(self):
        self.assertEqual(seguimiento.Monitor().carpetas(), [Path(self.tmp.name) / "nada" / "projects", self.linux])
        self.assertEqual(estadisticas.Analisis().carpetas()[1:], [self.linux])

    def test_la_barra_junta_las_dos_y_lee_wsl_mas_espaciado(self):
        monitor = self.monitor()
        with mock.patch.object(seguimiento.time, "monotonic", return_value=100.0) as reloj:
            self.assertEqual({s["id"]: s["tokens"] for s in monitor.actualizar(self.ahora)}, {"a": 15, "b": 15})
            self.linea(self.local / "p" / "a.jsonl", "m2")
            self.linea(self.linux / "p" / "b.jsonl", "m2")
            reloj.return_value = 101.5
            self.assertEqual({s["id"]: s["tokens"] for s in monitor.actualizar(self.ahora)}, {"a": 30, "b": 15})
            self.assertEqual(self.lecturas, 1)
            reloj.return_value = 100.0 + seguimiento.CADA_WSL
            self.assertEqual({s["id"]: s["tokens"] for s in monitor.actualizar(self.ahora)}, {"a": 30, "b": 30})

    def test_apagada_no_se_toca(self):
        self.prendida = False
        monitor = self.monitor()
        original = seguimiento.Monitor.archivos_de
        with mock.patch.object(monitor, "archivos_de", side_effect=original) as mirar:
            self.assertEqual([s["id"] for s in monitor.actualizar(self.ahora)], ["a"])
            self.assertEqual([c.args[0] for c in mirar.call_args_list], [self.local])

    def test_uso_recuerda_lo_de_wsl_apagado(self):
        analisis = estadisticas.Analisis(self.carpetas)
        self.assertEqual(analisis.actualizar(self.ahora)["lapsos"]["5h"]["tokens"], 30)
        self.prendida = False
        shutil.rmtree(self.linux)  # si la tocara, se notaría
        self.assertEqual(analisis.actualizar(self.ahora)["lapsos"]["5h"]["tokens"], 30)


class Hook(unittest.TestCase):
    def test_el_transcript_se_abre_por_la_carpeta_de_red(self):
        import mascota
        visto = {}
        evento = {"hook_event_name": "Stop", "transcript_path": "/home/yo/.claude/projects/p/a.jsonl", "cwd": "/home/yo/app"}
        with mock.patch.object(sys, "argv", ["mascota.py", "--estado", "listo", "--wsl", "Ubuntu"]), \
                mock.patch.object(mascota, "leer_evento", lambda: evento), \
                mock.patch.object(mascota, "log", lambda texto: None), \
                mock.patch.object(mascota, "cargar_config", side_effect=lambda ruta: visto.update(evento) or 1 / 0):
            self.assertEqual(mascota.main(), 0)
        self.assertEqual(visto["transcript_path"], "\\\\wsl.localhost\\Ubuntu\\home\\yo\\.claude\\projects\\p\\a.jsonl")
        self.assertEqual(mascota.proyecto(visto), "app")


if __name__ == "__main__":
    unittest.main()
