"""El atajo que va a la sesión que avisó: python -m unittest discover tests (sin registrar teclas)"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import atajo  # noqa: E402


class SinVer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mirada = ""
        for objeto, nombre, valor in ((atajo, "SIN_VER", Path(tmp.name) / "sin_ver"), (atajo.m, "log", lambda x: None),
                                      (atajo.terminal, "mirando", lambda v, chat: chat == self.mirada)):
            parche = mock.patch.object(objeto, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)

    def anotar(self, sesion, cuando):
        with mock.patch.object(atajo.time, "time", return_value=cuando):
            atajo.anotar(sesion, 7, f"chat {sesion}")

    def test_de_la_mas_reciente_a_la_mas_vieja_una_vez_cada_una(self):
        self.assertIsNone(atajo.siguiente())
        ahora = atajo.time.time()
        for i, sesion in enumerate("abcd"):
            self.anotar(sesion, ahora - 10 + i)
        self.anotar("a", ahora)                 # volvió a avisar: pasa adelante
        self.anotar("vieja", ahora - atajo.VENCE - 1)
        atajo.vista("c")                        # se le escribió o se fue con un clic
        self.mirada = "chat d"                  # ya se está mirando
        self.assertEqual([atajo.siguiente()["sesion"] for _ in range(2)], ["a", "b"])
        self.assertIsNone(atajo.siguiente())
        self.assertEqual(list(atajo.SIN_VER.iterdir()), [])

    def test_la_lista_distingue_las_que_no_viste(self):
        ahora = atajo.time.time()
        for sesion in ("nueva", "mirando", "sigue", "permiso"):
            atajo.anotar(sesion, 7, sesion, permiso=sesion == "permiso")
        self.anotar("cerrada", ahora - atajo.SIN_LISTA - 1)
        self.mirada = "mirando"  # abriste su pestaña a mano
        lista = [{"id": i, "titulo": i, "ventana": 7, "trabajando": i in ("sigue", "permiso")}
                 for i in ("vista", "mirando", "sigue", "nueva", "permiso")]
        atajo.marcar(lista)
        self.assertEqual([(s["id"], s["sin_ver"]) for s in lista],
                         [("nueva", True), ("permiso", True), ("vista", False), ("mirando", False), ("sigue", False)])
        self.assertEqual(set(atajo.sin_ver()), {"nueva", "sigue", "permiso"})
        self.mirada = ""
        atajo.marcar(lista)  # te fuiste a otra pestaña: sigue vista
        self.assertFalse(next(s for s in lista if s["id"] == "mirando")["sin_ver"])

    def test_la_que_se_cerro_se_olvida(self):
        atajo.anotar("cerrada", 7, "cerrada")
        atajo.anotar("otra", 7, "otra")
        atajo.marcar([], {"cerrada"})
        self.assertEqual(set(atajo.sin_ver()), {"otra"})

    def test_el_recordatorio_no_la_vuelve_a_marcar(self):
        self.assertTrue(atajo.m.sigue_esperando({"message": "Claude is waiting for your input"}))
        self.assertTrue(atajo.m.sigue_esperando({"notification_type": "idle_prompt"}))
        self.assertFalse(atajo.m.sigue_esperando({"message": "Claude needs your permission to use Bash"}))

    def test_archivo_roto_no_traba(self):
        self.anotar("a", atajo.time.time())
        (atajo.SIN_VER / "b.json").write_text("{", encoding="utf-8")
        self.assertEqual(atajo.siguiente()["sesion"], "a")
        self.assertIsNone(atajo.siguiente())

    def test_combinaciones(self):
        self.assertEqual(atajo.leer("Ctrl+Alt+J"), (0x3, ord("J")))
        self.assertEqual(atajo.leer("win + shift + f12"), (0xC, 0x7B))
        for mala in ("", "J", "Ctrl+", "Ctrl+Alt", "Hyper+J", "Ctrl+F25"):
            self.assertIsNone(atajo.leer(mala), mala)

    @unittest.skipUnless(os.name == "nt", "teclas de Windows")
    def test_registrar_y_soltar(self):
        a = atajo.Atajo(lambda: None)
        a.usar("Ctrl+Alt+Shift+Win+F23")
        self.assertTrue(a.hilo.is_alive())
        hilo = a.hilo
        a.soltar()
        self.assertFalse(hilo.is_alive())


if __name__ == "__main__":
    unittest.main()
