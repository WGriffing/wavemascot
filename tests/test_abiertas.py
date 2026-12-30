"""Las sesiones abiertas se listan aunque estén quietas: python -m unittest discover tests"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import seguimiento  # noqa: E402


class Abiertas(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.projects, self.sessions = Path(tmp.name) / "projects", Path(tmp.name) / "sessions"
        (self.projects / "p").mkdir(parents=True)
        self.sessions.mkdir()
        self.ahora = time.time()

    def sesion(self, ident: str, hace: float, pid: int | None = None, entrada: str = "", **datos) -> None:
        hora = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.ahora - hace))
        ruta = self.projects / "p" / f"{ident}.jsonl"
        ruta.write_text(json.dumps({"type": "user", "timestamp": hora, "cwd": "/x/app", "entrypoint": entrada,
                                    "message": {"content": "a"}})
                        + "\n", encoding="utf-8")
        os.utime(ruta, (self.ahora - hace,) * 2)
        if pid:
            (self.sessions / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": ident, **datos}),
                                                       encoding="utf-8")

    def monitor(self, ocultar: float = math.inf) -> seguimiento.Monitor:
        monitor = seguimiento.Monitor(carpeta=self.projects)
        monitor.ocultar = ocultar
        return monitor

    def ver(self, monitor=None) -> list[str]:
        return [s["id"] for s in (monitor or self.monitor()).actualizar(self.ahora)]

    def test_quieta_pero_abierta_se_lista(self):
        dia = 86400
        self.sesion("reciente", 60)
        self.sesion("abierta", 14 * dia, os.getpid(), kind="interactive")
        self.sesion("cerrada", 2 * dia, 2 ** 31 - 7, kind="interactive")  # quedó el archivo, no el proceso
        self.sesion("sin-anotar", dia)
        (self.sessions / "12.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.ver(), ["reciente", "abierta"])

    def test_al_cerrarla_se_va(self):
        self.sesion("abierta", 60, os.getpid(), "cli")
        self.sesion("cerrada", 60, None, "cli")
        self.sesion("colgada", 60, 2 ** 31 - 7, "cli")  # se cerró de golpe: quedó anotada
        self.sesion("app", 60, None, "claude-desktop")   # de esas no se sabe: a los 30 minutos, como siempre
        monitor = self.monitor(1800)
        self.assertEqual(set(self.ver(monitor)), {"abierta", "app"})
        self.assertEqual(monitor.cerradas, {"cerrada", "colgada"})

    def test_claude_code_viejo_no_las_anota(self):
        self.sessions.rmdir()
        self.sesion("reciente", 60, None, "cli")
        self.assertEqual(self.ver(), ["reciente"])

    def test_limite_elegido(self):
        dia = 86400
        self.sesion("abierta", 2 * dia, os.getpid())
        monitor = self.monitor(7 * dia)
        self.assertEqual(self.ver(monitor), ["abierta"])
        monitor.ocultar = dia                     # se cambia en los ajustes con la isla andando
        self.assertEqual(self.ver(monitor), [])
        monitor.ocultar = 7 * dia
        self.assertEqual(self.ver(monitor), ["abierta"])
        self.assertEqual(self.ver(seguimiento.Monitor(carpeta=self.projects)), [])  # de fábrica, 30 minutos

    def test_las_de_fondo_no(self):
        self.sesion("fondo", 7200, os.getpid(), kind="bg")
        self.assertEqual(self.ver(), [])

    def test_la_terminal_que_muestra_un_trabajo_de_fondo(self):
        self.sesion("vieja", 60, os.getpid(), "cli", kind="interactive", parkedJobId="t1")
        self.assertEqual(self.ver(), ["vieja"])  # el trabajo ya no corre: queda la de la terminal
        self.sesion("nueva", 30, os.getppid(), "cli", kind="bg", jobId="t1")
        self.assertEqual(self.ver(), ["nueva"])
        self.sesion("nueva", 30, os.getppid(), "cli", kind="bg", jobId="otro")  # ese no lo muestra nadie
        self.assertEqual(self.ver(), ["vieja"])

    @unittest.skipUnless(sys.platform == "linux", "/proc")
    def test_numero_de_proceso_reusado(self):
        self.sesion("vieja", 7200, os.getpid(), procStart="1")
        self.assertEqual(self.ver(), [])

    def test_las_pesadas_no_demoran_a_las_recientes(self):
        self.sesion("reciente", 60)
        self.sesion("abierta", 7200, os.getpid())
        monitor = self.monitor()
        with mock.patch.object(seguimiento, "TIEMPO_VIEJAS", -1.0):
            self.assertEqual(self.ver(monitor), ["reciente"])
        self.assertEqual(self.ver(monitor), ["reciente", "abierta"])


class Titulo(unittest.TestCase):
    def ver(self, *lineas: dict) -> set[str]:
        """El título según la isla y según el hook: tienen que coincidir (y ser el de la pestaña)."""
        import mascota
        datos = b"".join(json.dumps(x).encode() + b"\n" for x in lineas)
        t = seguimiento.Transcript(Path("x.jsonl"))
        for linea in datos.splitlines():
            t.procesar(linea)
        return {t.titulo, mascota.ultimo_titulo(datos)}

    def test_el_nombre_que_le_pusiste_gana(self):
        auto, mio = {"type": "ai-title", "aiTitle": "Uno automático"}, {"type": "custom-title", "customTitle": "mi-nombre"}
        self.assertEqual(self.ver(auto), {"Uno automático"})
        self.assertEqual(self.ver(auto, mio), {"mi-nombre"})
        self.assertEqual(self.ver(mio, auto), {"mi-nombre"})
        self.assertEqual(self.ver(mio, {"customTitle": "otro"}, auto), {"otro"})
        self.assertEqual(self.ver(mio, {"customTitle": ""}, auto), {"Uno automático"})


if __name__ == "__main__":
    unittest.main()
