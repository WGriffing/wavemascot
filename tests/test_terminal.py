"""Ir a la pestaña de una sesión en Windows Terminal: python -m unittest discover tests (sin tocar ventanas)"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mascota  # noqa: E402
import terminal as t  # noqa: E402


class Pestanas(unittest.TestCase):
    def setUp(self):
        self.enfocadas = []
        self.abiertas = {10: "✳ uno", 20: "◐ dos"}
        for objeto, nombre, valor in ((t.ventanas, "enfocar", lambda h: self.enfocadas.append(h) or bool(h)),
                                      (mascota, "log", lambda texto: None),
                                      (t, "abiertas", lambda: self.abiertas),
                                      (t, "es_terminal", lambda h: h in (10, 20)),
                                      (t, "_texto", lambda h: self.abiertas[h])):
            parche = mock.patch.object(objeto, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)

    def test_titulos(self):
        self.assertTrue(t.mismo("✳ Arreglar el login", "arreglar  el login"))
        self.assertFalse(t.mismo("✳ ABC-1", "ABC-10"))
        self.assertFalse(t.mismo("✳", ""))

    def test_la_que_se_ve_va_directo(self):
        with mock.patch.object(t, "elegir_pestana", side_effect=AssertionError):
            self.assertTrue(t.ir(10, "dos"))  # aunque el hook haya anotado otra ventana
        self.assertEqual(self.enfocadas, [20])

    def test_la_de_atras_se_busca(self):
        for encontrada, esperada in ((20, 20), (0, 10)):  # si no aparece, la ventana anotada
            with mock.patch.object(t, "elegir_pestana", return_value=encontrada) as elegir:
                self.assertTrue(t.ir(10, "tres"))
                t.esperar()
            elegir.assert_called_once_with(10, "tres")
            self.assertEqual(self.enfocadas.pop(), esperada)

    def test_sin_titulo_o_en_otra_terminal_como_antes(self):
        with mock.patch.object(t, "elegir_pestana", side_effect=AssertionError):
            t.ir(10, "")
            t.ir(99, "uno")
        self.assertEqual(self.enfocadas, [10, 99])

    def test_solo_se_la_mira_si_es_su_pestana(self):
        with mock.patch.object(t.ventanas, "ventana_activa", return_value=20), \
                mock.patch.object(t.ventanas, "tiene_el_foco", return_value=True) as foco:
            self.assertTrue(t.mirando(10, "dos"))
            self.assertFalse(t.mirando(10, "uno"))
            foco.assert_not_called()
            self.assertTrue(t.mirando(10, ""))   # sin título, como antes
            self.assertTrue(t.mirando(99, "uno"))


if __name__ == "__main__":
    unittest.main()
