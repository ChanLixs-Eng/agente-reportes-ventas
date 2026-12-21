# Copyright (c) 2026 Juan Luis Barrancos (GitHub: ChanLixs-Eng). Todos los derechos reservados.
# Muestra de portafolio. Prohibido copiar, modificar o reutilizar sin autorización escrita del autor.
# Ver el archivo LICENSE.
"""
Pruebas de exactitud del agente de reportes.

Cada cifra que devuelven los reportes se compara con un valor calculado de forma
INDEPENDIENTE: estas pruebas leen datos_erp.json directamente y recorren las
ventas a fuerza bruta, sumando en centavos enteros y dividiendo con fracciones
exactas (los reportes usan decimal.Decimal; aquí a propósito se usa otro camino).

También se prueban la interpretación de períodos en español y la elección de
herramienta del modo simulado. Ninguna prueba llama a la API.

Uso:
    python pruebas_exactitud.py
"""

from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from fractions import Fraction
from http.server import ThreadingHTTPServer
from pathlib import Path

os.environ["AGENTE_MODO_SIMULADO"] = "1"  # las pruebas nunca llaman a la API

import agente  # noqa: E402
import reportes  # noqa: E402
from agente import Periodo, interpretar_periodo, interpretar_periodos, interpretar_pregunta  # noqa: E402

BASE = Path(__file__).resolve().parent
with open(BASE / "datos_erp.json", encoding="utf-8") as f:
    DATOS = json.load(f)

VENTAS = DATOS["ventas"]
PRODUCTOS = {p["codigo"]: p for p in DATOS["productos"]}
SUCURSALES = DATOS["sucursales"]
HOY = date(2026, 12, 31)       # fecha de corte de los datos
AGOSTO = date(2026, 8, 15)     # otra fecha de referencia, a mitad de mes y de trimestre


# ---------------------------------------------------------------------------
# Cálculo independiente (enteros y fracciones, sin Decimal ni float)
# ---------------------------------------------------------------------------

def centavos(importe: str) -> int:
    """"186.50" -> 18650. Convierte el texto sin pasar por float."""
    entero, _, decimales = importe.partition(".")
    return int(entero) * 100 + int((decimales + "00")[:2])


def redondear(valor: Fraction, decimales: int = 2) -> str:
    """Redondeo comercial (la mitad se aleja de cero) hecho con enteros."""
    escala = 10 ** decimales
    n = abs(Fraction(valor)) * escala
    entero = (2 * n.numerator + n.denominator) // (2 * n.denominator)
    signo = "-" if valor < 0 and entero != 0 else ""
    return f"{signo}{entero // escala}.{entero % escala:0{decimales}d}"


def dinero(cts: int) -> str:
    return redondear(Fraction(cts, 100))


def porcentaje(parte: int, total: int) -> str | None:
    return None if total == 0 else redondear(Fraction(parte * 100, total))


def lineas(desde: str, hasta: str, **filtros) -> list[dict]:
    """Líneas de venta del período que cumplen los filtros (campo=valor), a fuerza bruta."""
    elegidas = []
    for v in VENTAS:
        if not (desde <= v["fecha"] <= hasta):
            continue
        if any(v[campo] != valor for campo, valor in filtros.items()):
            continue
        elegidas.append(v)
    return elegidas


def suma(filas: list[dict]) -> int:
    total = 0
    for v in filas:
        total += centavos(v["total"])
    return total


def unidades(filas: list[dict]) -> int:
    return sum(v["cantidad"] for v in filas)


def tickets(filas: list[dict]) -> int:
    return len({v["ticket"] for v in filas})


def stock_de(codigo: str, sucursal: str | None = None) -> int:
    return sum(s["cantidad"] for s in DATOS["stock"]
               if s["producto"] == codigo and (sucursal is None or s["sucursal"] == sucursal))


# ---------------------------------------------------------------------------
# Exactitud de los reportes
# ---------------------------------------------------------------------------

class PruebasDeExactitud(unittest.TestCase):

    def test_01_datos_coherentes(self):
        """Cada línea cumple total = cantidad x precio unitario y los 12 meses tienen ventas."""
        for v in VENTAS:
            self.assertEqual(centavos(v["total"]), v["cantidad"] * centavos(v["precio_unitario"]), v)
        self.assertEqual(sorted({v["fecha"][:7] for v in VENTAS}), [f"2026-{m:02d}" for m in range(1, 13)])
        self.assertEqual(len(PRODUCTOS), 25)
        self.assertEqual(len(SUCURSALES), 3)

    def test_02_total_del_anio(self):
        r = reportes.ventas_por_periodo("2026-01-01", "2026-12-31", "todas", False)
        self.assertEqual(r["totales"]["total"], dinero(suma(VENTAS)))
        self.assertEqual(r["totales"]["unidades"], unidades(VENTAS))
        self.assertEqual(r["totales"]["tickets"], tickets(VENTAS))
        self.assertEqual(r["totales"]["lineas"], len(VENTAS))
        self.assertEqual(r["filas"][0]["total"], dinero(suma(VENTAS)))

    def test_03_ticket_promedio(self):
        r = reportes.ventas_por_periodo("2026-01-01", "2026-12-31", "todas", False)
        self.assertEqual(r["totales"]["ticket_promedio"], redondear(Fraction(suma(VENTAS), 100 * tickets(VENTAS))))

    def test_04_cada_mes_por_separado(self):
        for mes in range(1, 13):
            desde = f"2026-{mes:02d}-01"
            hasta = reportes.fin_de_mes(2026, mes).isoformat()
            esperado = [v for v in VENTAS if v["fecha"][:7] == f"2026-{mes:02d}"]
            with self.subTest(mes=mes):
                t = reportes.ventas_por_periodo(desde, hasta, "todas", False)["totales"]
                self.assertEqual(t["total"], dinero(suma(esperado)))
                self.assertEqual(t["unidades"], unidades(esperado))
                self.assertEqual(t["tickets"], tickets(esperado))

    def test_05_desglose_por_mes(self):
        r = reportes.ventas_por_periodo("2026-01-01", "2026-12-31", "todas", True)
        self.assertEqual(len(r["filas"]), 12)
        por_mes = {}
        for v in VENTAS:
            por_mes[v["fecha"][:7]] = por_mes.get(v["fecha"][:7], 0) + centavos(v["total"])
        for fila in r["filas"]:
            self.assertEqual(fila["total"], dinero(por_mes[fila["desde"][:7]]), fila["periodo"])
        self.assertEqual(sum(centavos(f["total"]) for f in r["filas"]), suma(VENTAS))
        self.assertEqual(r["totales"]["promedio_mensual"], redondear(Fraction(suma(VENTAS), 1200)))
        mejor = max(por_mes, key=por_mes.get)
        self.assertEqual(r["totales"]["ventas_mejor_mes"], dinero(por_mes[mejor]))
        self.assertEqual(r["totales"]["mejor_mes"], f"{reportes.MESES[int(mejor[5:]) - 1]} 2026")

    def test_06_desglose_por_mes_con_meses_parciales(self):
        r = reportes.ventas_por_periodo("2026-02-10", "2026-04-20", "La Paz", True)
        self.assertEqual([(f["desde"], f["hasta"]) for f in r["filas"]],
                         [("2026-02-10", "2026-02-28"), ("2026-03-01", "2026-03-31"), ("2026-04-01", "2026-04-20")])
        for fila in r["filas"]:
            esperado = lineas(fila["desde"], fila["hasta"], sucursal="La Paz")
            self.assertEqual(fila["total"], dinero(suma(esperado)))
            self.assertEqual(fila["tickets"], tickets(esperado))

    def test_07_ventas_de_una_sucursal(self):
        for sucursal in SUCURSALES:
            esperado = lineas("2026-12-01", "2026-12-31", sucursal=sucursal)
            with self.subTest(sucursal=sucursal):
                t = reportes.ventas_por_periodo("2026-12-01", "2026-12-31", sucursal, False)["totales"]
                self.assertEqual(t["total"], dinero(suma(esperado)))
                self.assertEqual(t["unidades"], unidades(esperado))
                self.assertEqual(t["ticket_promedio"], redondear(Fraction(suma(esperado), 100 * tickets(esperado))))

    def test_08_ventas_por_sucursal_en_noviembre(self):
        r = reportes.ventas_por_sucursal("2026-11-01", "2026-11-30")
        total = suma(lineas("2026-11-01", "2026-11-30"))
        self.assertEqual(r["totales"]["total"], dinero(total))
        self.assertEqual(len(r["filas"]), 3)
        for fila in r["filas"]:
            esperado = lineas("2026-11-01", "2026-11-30", sucursal=fila["sucursal"])
            self.assertEqual(fila["total"], dinero(suma(esperado)))
            self.assertEqual(fila["unidades"], unidades(esperado))
            self.assertEqual(fila["tickets"], tickets(esperado))
            self.assertEqual(fila["participacion_pct"], porcentaje(suma(esperado), total))
        orden = sorted(SUCURSALES, key=lambda s: -suma(lineas("2026-11-01", "2026-11-30", sucursal=s)))
        self.assertEqual([f["sucursal"] for f in r["filas"]], orden)

    def test_09_ventas_por_vendedor_del_anio(self):
        r = reportes.ventas_por_vendedor("2026-01-01", "2026-12-31", "todas")
        total = suma(VENTAS)
        self.assertEqual(len(r["filas"]), len(DATOS["vendedores"]))
        for fila in r["filas"]:
            esperado = [v for v in VENTAS if v["vendedor"] == fila["vendedor"]]
            self.assertEqual(fila["total"], dinero(suma(esperado)))
            self.assertEqual(fila["tickets"], tickets(esperado))
            self.assertEqual(fila["participacion_pct"], porcentaje(suma(esperado), total))
        por_vendedor = {}
        for v in VENTAS:
            por_vendedor[v["vendedor"]] = por_vendedor.get(v["vendedor"], 0) + centavos(v["total"])
        self.assertEqual(r["filas"][0]["vendedor"], max(por_vendedor, key=por_vendedor.get))
        self.assertEqual(sum(centavos(f["total"]) for f in r["filas"]), total)

    def test_10_vendedores_de_una_sucursal(self):
        r = reportes.ventas_por_vendedor("2026-07-01", "2026-09-30", "Cochabamba")
        nombres = {v["nombre"] for v in DATOS["vendedores"] if v["sucursal"] == "Cochabamba"}
        self.assertEqual({f["vendedor"] for f in r["filas"]}, nombres)
        self.assertEqual(r["totales"]["total"], dinero(suma(lineas("2026-07-01", "2026-09-30", sucursal="Cochabamba"))))

    def test_11_top_5_del_ultimo_trimestre(self):
        r = reportes.ventas_por_producto("2026-10-01", "2026-12-31", 5, "todas", "todas", "", "total")
        periodo = lineas("2026-10-01", "2026-12-31")
        por_producto = {}
        for v in periodo:
            por_producto[v["producto"]] = por_producto.get(v["producto"], 0) + centavos(v["total"])
        ranking = sorted(por_producto, key=lambda c: (-por_producto[c], c))[:5]
        self.assertEqual([f["codigo"] for f in r["filas"]], ranking)
        for fila in r["filas"]:
            self.assertEqual(fila["total"], dinero(por_producto[fila["codigo"]]))
            self.assertEqual(fila["participacion_pct"], porcentaje(por_producto[fila["codigo"]], suma(periodo)))
        listado = sum(por_producto[c] for c in ranking)
        self.assertEqual(r["totales"]["total"], dinero(suma(periodo)))
        self.assertEqual(r["totales"]["total_listado"], dinero(listado))
        self.assertEqual(r["totales"]["participacion_listado_pct"], porcentaje(listado, suma(periodo)))
        self.assertEqual(r["totales"]["productos_con_ventas"], len(por_producto))

    def test_12_ranking_por_unidades(self):
        r = reportes.ventas_por_producto("2026-01-01", "2026-03-31", 3, "todas", "La Paz", "", "unidades")
        por_producto = {}
        for v in lineas("2026-01-01", "2026-03-31", sucursal="La Paz"):
            por_producto[v["producto"]] = por_producto.get(v["producto"], 0) + v["cantidad"]
        ranking = sorted(por_producto, key=lambda c: (-por_producto[c], c))[:3]
        self.assertEqual([(f["codigo"], f["unidades"]) for f in r["filas"]], [(c, por_producto[c]) for c in ranking])

    def test_13_ventas_de_un_producto(self):
        codigo = next(c for c, p in PRODUCTOS.items() if p["nombre"].startswith("Aceite"))
        esperado = lineas("2026-03-01", "2026-03-15", producto=codigo)
        r = reportes.ventas_por_producto("2026-03-01", "2026-03-15", 0, "todas", "todas", "aceite", "total")
        self.assertEqual(len(r["filas"]), 1)
        self.assertEqual(r["filas"][0]["total"], dinero(suma(esperado)))
        self.assertEqual(r["filas"][0]["unidades"], unidades(esperado))
        por_codigo = reportes.ventas_por_producto("2026-03-01", "2026-03-15", 0, "todas", "todas", codigo, "total")
        self.assertEqual(por_codigo["totales"]["total"], dinero(suma(esperado)))

    def test_14_ventas_de_una_categoria(self):
        bebidas = {c for c, p in PRODUCTOS.items() if p["categoria"] == "Bebidas"}
        esperado = [v for v in lineas("2026-10-01", "2026-11-30") if v["producto"] in bebidas]
        r = reportes.ventas_por_producto("2026-10-01", "2026-11-30", 0, "Bebidas", "todas", "", "total")
        self.assertEqual(r["totales"]["total"], dinero(suma(esperado)))
        self.assertEqual(r["totales"]["unidades"], unidades(esperado))
        self.assertEqual({f["codigo"] for f in r["filas"]}, {v["producto"] for v in esperado})

    def test_15_comparar_octubre_con_noviembre(self):
        r = reportes.comparar_periodos("2026-10-01", "2026-10-31", "2026-11-01", "2026-11-30", "todas")
        octubre, noviembre = lineas("2026-10-01", "2026-10-31"), lineas("2026-11-01", "2026-11-30")
        self.assertEqual(r["filas"][0]["total"], dinero(suma(octubre)))
        self.assertEqual(r["filas"][1]["total"], dinero(suma(noviembre)))
        t = r["totales"]
        self.assertEqual(t["diferencia_total"], dinero(suma(noviembre) - suma(octubre)))
        self.assertEqual(t["variacion_total_pct"], porcentaje(suma(noviembre) - suma(octubre), suma(octubre)))
        self.assertEqual(t["diferencia_unidades"], unidades(noviembre) - unidades(octubre))
        self.assertEqual(t["variacion_unidades_pct"],
                         porcentaje(unidades(noviembre) - unidades(octubre), unidades(octubre)))
        self.assertEqual(t["diferencia_tickets"], tickets(noviembre) - tickets(octubre))
        self.assertEqual(t["variacion_tickets_pct"], porcentaje(tickets(noviembre) - tickets(octubre), tickets(octubre)))

    def test_16_comparar_cuando_las_ventas_bajan(self):
        diciembre, enero = lineas("2026-12-01", "2026-12-31"), lineas("2026-01-01", "2026-01-31")
        self.assertLess(suma(enero), suma(diciembre))  # la prueba necesita una caída
        r = reportes.comparar_periodos("2026-12-01", "2026-12-31", "2026-01-01", "2026-01-31", "Santa Cruz")
        a = lineas("2026-12-01", "2026-12-31", sucursal="Santa Cruz")
        b = lineas("2026-01-01", "2026-01-31", sucursal="Santa Cruz")
        self.assertEqual(r["totales"]["diferencia_total"], dinero(suma(b) - suma(a)))
        self.assertEqual(r["totales"]["variacion_total_pct"], porcentaje(suma(b) - suma(a), suma(a)))
        self.assertTrue(r["totales"]["diferencia_total"].startswith("-"))
        self.assertTrue(r["totales"]["variacion_total_pct"].startswith("-"))

    def test_17_comparar_contra_un_periodo_sin_ventas(self):
        r = reportes.comparar_periodos("2025-12-01", "2025-12-31", "2026-12-01", "2026-12-31", "todas")
        self.assertEqual(r["filas"][0]["total"], "0.00")
        self.assertIsNone(r["totales"]["variacion_total_pct"])  # no se divide entre cero
        self.assertEqual(r["totales"]["diferencia_total"], dinero(suma(lineas("2026-12-01", "2026-12-31"))))
        self.assertTrue(r["avisos"])

    def test_18_stock_actual_completo(self):
        r = reportes.stock_actual("", "todas", "todas")
        self.assertEqual(len(r["filas"]), 25)
        valor = 0
        for fila in r["filas"]:
            codigo = fila["codigo"]
            self.assertEqual(fila["stock"], stock_de(codigo))
            for sucursal in SUCURSALES:
                self.assertEqual(fila[sucursal], stock_de(codigo, sucursal))
            self.assertEqual(fila["valor_costo"], dinero(stock_de(codigo) * centavos(PRODUCTOS[codigo]["costo"])))
            valor += stock_de(codigo) * centavos(PRODUCTOS[codigo]["costo"])
        self.assertEqual(r["totales"]["unidades"], sum(s["cantidad"] for s in DATOS["stock"]))
        self.assertEqual(r["totales"]["valor_costo"], dinero(valor))

    def test_19_stock_con_filtros(self):
        r = reportes.stock_actual("", "Limpieza", "Santa Cruz")
        codigos = [c for c, p in PRODUCTOS.items() if p["categoria"] == "Limpieza"]
        self.assertEqual([f["codigo"] for f in r["filas"]], sorted(codigos))
        self.assertEqual(r["totales"]["unidades"], sum(stock_de(c, "Santa Cruz") for c in codigos))
        self.assertEqual(r["totales"]["valor_costo"],
                         dinero(sum(stock_de(c, "Santa Cruz") * centavos(PRODUCTOS[c]["costo"]) for c in codigos)))
        arroz = reportes.stock_actual("arroz", "todas", "La Paz")
        codigo = next(c for c, p in PRODUCTOS.items() if p["nombre"].startswith("Arroz"))
        self.assertEqual([f["stock"] for f in arroz["filas"]], [stock_de(codigo, "La Paz")])

    def test_20_productos_bajo_minimo(self):
        r = reportes.productos_bajo_minimo("todas", "todas")
        esperado, faltantes, costo = set(), 0, 0
        for s in DATOS["stock"]:
            p = PRODUCTOS[s["producto"]]
            if s["cantidad"] < p["stock_minimo"]:
                esperado.add((s["producto"], s["sucursal"]))
                faltantes += p["stock_minimo"] - s["cantidad"]
                costo += (p["stock_minimo"] - s["cantidad"]) * centavos(p["costo"])
        self.assertGreater(len(esperado), 0)
        self.assertEqual({(f["codigo"], f["sucursal"]) for f in r["filas"]}, esperado)
        for fila in r["filas"]:
            self.assertEqual(fila["faltante"], fila["stock_minimo"] - stock_de(fila["codigo"], fila["sucursal"]))
        self.assertEqual(r["totales"]["casos"], len(esperado))
        self.assertEqual(r["totales"]["productos_distintos"], len({c for c, _ in esperado}))
        self.assertEqual(r["totales"]["unidades_faltantes"], faltantes)
        self.assertEqual(r["totales"]["costo_reposicion"], dinero(costo))

    def test_21_bajo_minimo_por_sucursal(self):
        for sucursal in SUCURSALES:
            esperado = {s["producto"] for s in DATOS["stock"]
                        if s["sucursal"] == sucursal and s["cantidad"] < PRODUCTOS[s["producto"]]["stock_minimo"]}
            with self.subTest(sucursal=sucursal):
                r = reportes.productos_bajo_minimo(sucursal, "todas")
                self.assertEqual({f["codigo"] for f in r["filas"]}, esperado)

    def test_22_rotacion_de_inventario(self):
        r = reportes.rotacion_de_inventario("2026-10-01", "2026-12-31", "todas", "todas", "")
        dias = (date(2026, 12, 31) - date(2026, 10, 1)).days + 1
        self.assertEqual(r["totales"]["dias_periodo"], dias)
        self.assertEqual(len(r["filas"]), 25)
        total_vendidas = total_stock = 0
        for fila in r["filas"]:
            vendidas = unidades(lineas("2026-10-01", "2026-12-31", producto=fila["codigo"]))
            stock = stock_de(fila["codigo"])
            total_vendidas, total_stock = total_vendidas + vendidas, total_stock + stock
            self.assertEqual(fila["unidades_vendidas"], vendidas)
            self.assertEqual(fila["stock"], stock)
            self.assertEqual(fila["venta_diaria"], redondear(Fraction(vendidas, dias)))
            self.assertEqual(fila["dias_cobertura"], redondear(Fraction(stock * dias, vendidas), 1))
            self.assertEqual(fila["rotacion"], redondear(Fraction(vendidas, stock)))
        self.assertEqual(r["totales"]["dias_cobertura"], redondear(Fraction(total_stock * dias, total_vendidas), 1))
        coberturas = [Fraction(f["dias_cobertura"]) for f in r["filas"]]
        self.assertEqual(coberturas, sorted(coberturas))  # primero los que se agotan antes

    def test_23_rotacion_de_productos_sin_ventas(self):
        r = reportes.rotacion_de_inventario("2026-01-01", "2026-01-01", "todas", "Cochabamba", "")
        vendidos = {v["producto"] for v in lineas("2026-01-01", "2026-01-01", sucursal="Cochabamba")}
        self.assertLess(len(vendidos), 25)
        for fila in r["filas"]:
            if fila["codigo"] not in vendidos:
                self.assertEqual(fila["unidades_vendidas"], 0)
                self.assertIsNone(fila["dias_cobertura"])  # sin ventas no hay cobertura que estimar

    def test_24_margen_de_bebidas(self):
        r = reportes.margen_por_producto("2026-01-01", "2026-12-31", "Bebidas", "todas", "")
        t_ingresos = t_costo = 0
        self.assertEqual({f["codigo"] for f in r["filas"]},
                         {c for c, p in PRODUCTOS.items() if p["categoria"] == "Bebidas"})
        for fila in r["filas"]:
            ventas = [v for v in VENTAS if v["producto"] == fila["codigo"]]
            ingresos, costo = suma(ventas), unidades(ventas) * centavos(PRODUCTOS[fila["codigo"]]["costo"])
            t_ingresos, t_costo = t_ingresos + ingresos, t_costo + costo
            self.assertEqual(fila["ingresos"], dinero(ingresos))
            self.assertEqual(fila["costo"], dinero(costo))
            self.assertEqual(fila["margen"], dinero(ingresos - costo))
            self.assertEqual(fila["margen_pct"], porcentaje(ingresos - costo, ingresos))
        self.assertEqual(r["totales"]["ingresos"], dinero(t_ingresos))
        self.assertEqual(r["totales"]["costo"], dinero(t_costo))
        self.assertEqual(r["totales"]["margen"], dinero(t_ingresos - t_costo))
        self.assertEqual(r["totales"]["margen_pct"], porcentaje(t_ingresos - t_costo, t_ingresos))
        margenes = [centavos(f["margen"]) for f in r["filas"]]
        self.assertEqual(margenes, sorted(margenes, reverse=True))

    def test_25_margen_general_y_ventas_cuadran(self):
        margen = reportes.margen_por_producto("2026-04-01", "2026-06-30", "todas", "La Paz", "")
        ventas = lineas("2026-04-01", "2026-06-30", sucursal="La Paz")
        costo = sum(v["cantidad"] * centavos(PRODUCTOS[v["producto"]]["costo"]) for v in ventas)
        self.assertEqual(margen["totales"]["ingresos"], dinero(suma(ventas)))
        self.assertEqual(margen["totales"]["margen"], dinero(suma(ventas) - costo))
        self.assertEqual(margen["totales"]["ingresos"],
                         reportes.ventas_por_periodo("2026-04-01", "2026-06-30", "La Paz", False)["totales"]["total"])

    def test_26_periodo_sin_datos(self):
        r = reportes.ventas_por_periodo("2025-01-01", "2025-01-31", "todas", False)
        self.assertEqual(r["totales"]["total"], "0.00")
        self.assertEqual(r["totales"]["tickets"], 0)
        self.assertIsNone(r["totales"]["ticket_promedio"])
        self.assertTrue(r["avisos"])
        self.assertEqual(reportes.ventas_por_producto("2025-01-01", "2025-01-31", 5, "todas", "todas", "", "total")["filas"], [])

    def test_27_parametros_invalidos(self):
        with self.assertRaises(ValueError):
            reportes.ventas_por_periodo("2026-12-31", "2026-01-01", "todas", False)  # período al revés
        with self.assertRaises(ValueError):
            reportes.ventas_por_periodo("31/12/2026", "2026-12-31", "todas", False)  # formato de fecha
        with self.assertRaises(ValueError):
            reportes.ventas_por_vendedor("2026-01-01", "2026-12-31", "Sucre")        # sucursal inexistente
        with self.assertRaises(ValueError):
            reportes.stock_actual("", "Juguetes", "todas")                           # categoría inexistente
        with self.assertRaises(ValueError):
            reportes.ejecutar("borrar_ventas", {})                                   # herramienta inexistente
        with self.assertRaises(ValueError):
            reportes.ejecutar("ventas_por_sucursal", {"desde": "2026-01-01"})        # falta un parámetro
        texto, evento, hubo_error = agente.ejecutar_herramienta("ventas_por_sucursal", {"desde": "x", "hasta": "y"})
        self.assertTrue(hubo_error)
        self.assertEqual(evento["tipo"], "error")
        self.assertTrue(texto.startswith("Error:"))

    def test_28_esquemas_estrictos_y_ejecutables(self):
        ejemplos = {"desde": "2026-11-01", "hasta": "2026-11-30", "desde_a": "2026-10-01", "hasta_a": "2026-10-31",
                    "desde_b": "2026-11-01", "hasta_b": "2026-11-30", "sucursal": "todas", "categoria": "todas",
                    "producto": "", "top_n": 5, "por_mes": True, "ordenar_por": "total"}
        self.assertEqual(len(reportes.HERRAMIENTAS), 9)
        for herramienta in reportes.HERRAMIENTAS:
            esquema = herramienta["input_schema"]
            with self.subTest(herramienta=herramienta["name"]):
                self.assertIs(herramienta["strict"], True)
                self.assertIs(esquema["additionalProperties"], False)
                self.assertEqual(esquema["required"], list(esquema["properties"]))
                resultado = reportes.ejecutar(herramienta["name"], {k: ejemplos[k] for k in esquema["properties"]})
                self.assertEqual(resultado["reporte"], herramienta["name"])
                claves = {c["clave"] for c in resultado["columnas"]}
                for fila in resultado["filas"]:
                    self.assertTrue(claves <= set(fila), herramienta["name"])
                self.assertEqual({c["clave"] for c in resultado["campos_totales"]}, set(resultado["totales"]))
                json.dumps(resultado)  # todo el resultado se puede enviar como JSON

    def test_29_formato_de_cifras(self):
        self.assertEqual(reportes.formato_bs("1234567.5"), "Bs 1.234.567,50")
        self.assertEqual(reportes.formato_bs("0.00"), "Bs 0,00")
        self.assertEqual(reportes.formato_bs("-950.10"), "Bs -950,10")
        self.assertEqual(reportes.formato_valor("46.81", "porcentaje"), "46,81 %")
        self.assertEqual(reportes.formato_valor("180.1", "decimal"), "180,1")
        self.assertEqual(reportes.formato_valor(18740, "entero"), "18.740")
        self.assertEqual(reportes.formato_valor(None, "moneda"), "no aplica")

    def test_30_texto_para_el_modelo_lleva_las_cifras_exactas(self):
        r = reportes.ventas_por_sucursal("2026-11-01", "2026-11-30")
        texto = reportes.texto_para_modelo(r)
        self.assertIn(reportes.formato_bs(dinero(suma(lineas("2026-11-01", "2026-11-30")))), texto)
        for sucursal in SUCURSALES:
            self.assertIn(reportes.formato_bs(dinero(suma(lineas("2026-11-01", "2026-11-30", sucursal=sucursal)))), texto)

    def test_31_etiquetas_de_periodo(self):
        casos = {
            ("2026-11-01", "2026-11-30"): "noviembre de 2026",
            ("2026-01-01", "2026-12-31"): "2026",
            ("2026-10-01", "2026-12-31"): "octubre a diciembre de 2026",
            ("2025-11-01", "2026-02-28"): "noviembre de 2025 a febrero de 2026",
            ("2026-03-01", "2026-03-15"): "1 al 15 de marzo de 2026",
            ("2026-03-10", "2026-04-05"): "10 de marzo al 5 de abril de 2026",
            ("2026-03-05", "2026-03-05"): "5 de marzo de 2026",
        }
        for (desde, hasta), esperado in casos.items():
            self.assertEqual(reportes.etiqueta_periodo(date.fromisoformat(desde), date.fromisoformat(hasta)), esperado)
        self.assertEqual(reportes.con_preposicion("noviembre de 2026"), "de noviembre de 2026")
        self.assertEqual(reportes.con_preposicion("1 al 15 de marzo de 2026"), "del 1 al 15 de marzo de 2026")
        self.assertEqual(reportes.con_preposicion("2026"), "de 2026")


# ---------------------------------------------------------------------------
# Interpretación de períodos (función pura)
# ---------------------------------------------------------------------------

def P(desde: str, hasta: str) -> Periodo:
    return Periodo(date.fromisoformat(desde), date.fromisoformat(hasta))


class PruebasDePeriodos(unittest.TestCase):

    def comprobar(self, hoy: date, casos: dict):
        for texto, esperado in casos.items():
            with self.subTest(texto=texto, hoy=hoy.isoformat()):
                self.assertEqual(interpretar_periodo(texto, hoy), esperado)

    def test_meses_por_nombre(self):
        self.comprobar(HOY, {
            "¿cuánto vendimos en noviembre?": P("2026-11-01", "2026-11-30"),
            "ventas de febrero": P("2026-02-01", "2026-02-28"),
            "ventas de marzo de 2025": P("2025-03-01", "2025-03-31"),
            "ventas de Setiembre": P("2026-09-01", "2026-09-30"),
            "febrero de 2028": P("2028-02-01", "2028-02-29"),          # año bisiesto
            "la mayor venta de mayo": P("2026-05-01", "2026-05-31"),   # "mayor" no es un mes
        })
        # Sin año, el mes más reciente que no sea posterior a la fecha de referencia.
        self.comprobar(AGOSTO, {"noviembre": P("2025-11-01", "2025-11-30"), "julio": P("2026-07-01", "2026-07-31")})

    def test_rangos_de_meses(self):
        self.comprobar(HOY, {
            "de enero a marzo": P("2026-01-01", "2026-03-31"),
            "entre octubre y diciembre de 2026": P("2026-10-01", "2026-12-31"),
            "desde noviembre de 2025 hasta febrero de 2026": P("2025-11-01", "2026-02-28"),
            "ventas abril a junio": P("2026-04-01", "2026-06-30"),
        })

    def test_fechas_explicitas(self):
        self.comprobar(HOY, {
            "del 1 al 15 de marzo": P("2026-03-01", "2026-03-15"),
            "entre el 10 y el 20 de julio de 2026": P("2026-07-10", "2026-07-20"),
            "del 2026-03-01 al 2026-03-15": P("2026-03-01", "2026-03-15"),
            "desde el 01/03/2026 hasta el 15/03/2026": P("2026-03-01", "2026-03-15"),
            "del 20 de marzo al 5 de abril de 2026": P("2026-03-20", "2026-04-05"),
            "ventas del 5 de marzo de 2026": P("2026-03-05", "2026-03-05"),
            "ventas del 2026-07-04": P("2026-07-04", "2026-07-04"),
            "top 5 de marzo": P("2026-03-01", "2026-03-31"),           # no es el 5 de marzo
        })

    def test_trimestres_semestres_y_anios(self):
        self.comprobar(HOY, {
            "primer trimestre": P("2026-01-01", "2026-03-31"),
            "cuarto trimestre de 2025": P("2025-10-01", "2025-12-31"),
            "segundo semestre": P("2026-07-01", "2026-12-31"),
            "ventas de 2026": P("2026-01-01", "2026-12-31"),
            "en 2025": P("2025-01-01", "2025-12-31"),
        })

    def test_periodos_relativos_a_fin_de_anio(self):
        self.comprobar(HOY, {
            "último trimestre": P("2026-10-01", "2026-12-31"),     # el 31/12 el trimestre ya está completo
            "trimestre pasado": P("2026-07-01", "2026-09-30"),
            "este trimestre": P("2026-10-01", "2026-12-31"),
            "último mes": P("2026-12-01", "2026-12-31"),
            "mes pasado": P("2026-11-01", "2026-11-30"),
            "mes anterior": P("2026-11-01", "2026-11-30"),
            "este mes": P("2026-12-01", "2026-12-31"),
            "este año": P("2026-01-01", "2026-12-31"),
            "último año": P("2026-01-01", "2026-12-31"),
            "año pasado": P("2025-01-01", "2025-12-31"),
            "últimos 3 meses": P("2026-10-01", "2026-12-31"),
            "último semestre": P("2026-07-01", "2026-12-31"),
            "hoy": P("2026-12-31", "2026-12-31"),
            "ayer": P("2026-12-30", "2026-12-30"),
        })

    def test_periodos_relativos_a_mitad_de_mes(self):
        self.comprobar(AGOSTO, {
            "último trimestre": P("2026-04-01", "2026-06-30"),
            "trimestre pasado": P("2026-04-01", "2026-06-30"),
            "este trimestre": P("2026-07-01", "2026-08-15"),
            "último mes": P("2026-07-01", "2026-07-31"),
            "mes pasado": P("2026-07-01", "2026-07-31"),
            "este mes": P("2026-08-01", "2026-08-15"),
            "en lo que va del año": P("2026-01-01", "2026-08-15"),
            "último año": P("2025-01-01", "2025-12-31"),
            "últimos 3 meses": P("2026-05-01", "2026-07-31"),
            "últimos dos meses": P("2026-06-01", "2026-07-31"),
            "últimos 7 días": P("2026-08-09", "2026-08-15"),
            "últimas 2 semanas": P("2026-08-02", "2026-08-15"),
            "última semana": P("2026-08-09", "2026-08-15"),
            "semana pasada": P("2026-08-03", "2026-08-09"),            # de lunes a domingo
            "esta semana": P("2026-08-10", "2026-08-15"),
            "último semestre": P("2026-01-01", "2026-06-30"),
        })

    def test_varios_periodos_y_ninguno(self):
        self.assertEqual(interpretar_periodos("compara octubre con noviembre", HOY),
                         [P("2026-10-01", "2026-10-31"), P("2026-11-01", "2026-11-30")])
        self.assertEqual(interpretar_periodos("primer trimestre contra el segundo trimestre de 2026", HOY),
                         [P("2026-01-01", "2026-03-31"), P("2026-04-01", "2026-06-30")])
        for texto in ("ventas por mes", "¿qué productos están bajo mínimo?", "hola", "31 de febrero de 2026"):
            with self.subTest(texto=texto):
                self.assertEqual(interpretar_periodos(texto, HOY), [])
                self.assertIsNone(interpretar_periodo(texto, HOY))

    def test_periodo_previo(self):
        self.assertEqual(agente.periodo_previo(P("2026-12-01", "2026-12-31")), P("2026-11-01", "2026-11-30"))
        self.assertEqual(agente.periodo_previo(P("2026-01-01", "2026-03-31")), P("2025-10-01", "2025-12-31"))
        self.assertEqual(agente.periodo_previo(P("2026-03-11", "2026-03-20")), P("2026-03-01", "2026-03-10"))


# ---------------------------------------------------------------------------
# Modo simulado: de la pregunta a la herramienta, y respuesta con cifras exactas
# ---------------------------------------------------------------------------

class PruebasDelModoSimulado(unittest.TestCase):

    def plan(self, pregunta: str) -> tuple[str, dict]:
        resultado = interpretar_pregunta(pregunta, HOY)
        self.assertIsNotNone(resultado, pregunta)
        return resultado[0], resultado[1]

    def test_no_se_importa_el_sdk(self):
        self.assertTrue(agente.MODO_SIMULADO)
        self.assertNotIn("anthropic", sys.modules)  # el modo simulado no necesita el paquete

    def test_preguntas_de_ejemplo(self):
        casos = {
            "¿Cuánto vendimos en noviembre por sucursal?":
                ("ventas_por_sucursal", {"desde": "2026-11-01", "hasta": "2026-11-30"}),
            "Top 5 productos del último trimestre":
                ("ventas_por_producto", {"desde": "2026-10-01", "hasta": "2026-12-31", "top_n": 5,
                                         "categoria": "todas", "sucursal": "todas", "producto": "",
                                         "ordenar_por": "total"}),
            "¿Qué productos están por debajo del stock mínimo?":
                ("productos_bajo_minimo", {"sucursal": "todas", "categoria": "todas"}),
            "Compara octubre con noviembre":
                ("comparar_periodos", {"desde_a": "2026-10-01", "hasta_a": "2026-10-31", "desde_b": "2026-11-01",
                                       "hasta_b": "2026-11-30", "sucursal": "todas"}),
            "¿Quién fue el mejor vendedor de 2026?":
                ("ventas_por_vendedor", {"desde": "2026-01-01", "hasta": "2026-12-31", "sucursal": "todas"}),
            "Margen de los productos de la categoría bebidas":
                ("margen_por_producto", {"desde": "2026-01-01", "hasta": "2026-12-31", "categoria": "Bebidas",
                                         "sucursal": "todas", "producto": ""}),
        }
        for pregunta, esperado in casos.items():
            with self.subTest(pregunta=pregunta):
                self.assertEqual(self.plan(pregunta), esperado)

    def test_otras_preguntas(self):
        casos = {
            "Rotación de inventario de Abarrotes":
                ("rotacion_de_inventario", {"desde": "2026-10-01", "hasta": "2026-12-31", "categoria": "Abarrotes",
                                            "sucursal": "todas", "producto": ""}),
            "¿Cuánto stock hay de arroz en La Paz?":
                ("stock_actual", {"producto": "arroz", "categoria": "todas", "sucursal": "La Paz"}),
            "Ventas por mes del primer semestre":
                ("ventas_por_periodo", {"desde": "2026-01-01", "hasta": "2026-06-30", "sucursal": "todas",
                                        "por_mes": True}),
            "ventas de la sucursal Santa Cruz en diciembre":
                ("ventas_por_periodo", {"desde": "2026-12-01", "hasta": "2026-12-31", "sucursal": "Santa Cruz",
                                        "por_mes": False}),
            "¿Cuánto vendimos de aceite del 1 al 15 de marzo?":
                ("ventas_por_producto", {"desde": "2026-03-01", "hasta": "2026-03-15", "top_n": 0,
                                         "categoria": "todas", "sucursal": "todas", "producto": "aceite",
                                         "ordenar_por": "total"}),
            "los 3 productos más vendidos en unidades en La Paz entre enero y marzo":
                ("ventas_por_producto", {"desde": "2026-01-01", "hasta": "2026-03-31", "top_n": 3,
                                         "categoria": "todas", "sucursal": "La Paz", "producto": "",
                                         "ordenar_por": "unidades"}),
            "¿Cómo nos fue este mes frente al mes pasado?":
                ("comparar_periodos", {"desde_a": "2026-11-01", "hasta_a": "2026-11-30", "desde_b": "2026-12-01",
                                       "hasta_b": "2026-12-31", "sucursal": "todas"}),
            "Compara las ventas entre el primer trimestre y el segundo trimestre en Cochabamba":
                ("comparar_periodos", {"desde_a": "2026-01-01", "hasta_a": "2026-03-31", "desde_b": "2026-04-01",
                                       "hasta_b": "2026-06-30", "sucursal": "Cochabamba"}),
            "¿Crecimos en diciembre?":
                ("comparar_periodos", {"desde_a": "2026-11-01", "hasta_a": "2026-11-30", "desde_b": "2026-12-01",
                                       "hasta_b": "2026-12-31", "sucursal": "todas"}),
            "ventas de octubre y noviembre":
                ("ventas_por_periodo", {"desde": "2026-10-01", "hasta": "2026-11-30", "sucursal": "todas",
                                        "por_mes": False}),
            "¿Qué hay que reponer en Santa Cruz?":
                ("productos_bajo_minimo", {"sucursal": "Santa Cruz", "categoria": "todas"}),
            "Rentabilidad del detergente en el segundo semestre":
                ("margen_por_producto", {"desde": "2026-07-01", "hasta": "2026-12-31", "categoria": "todas",
                                         "sucursal": "todas", "producto": "detergente"}),
            "inventario de la categoría limpieza":
                ("stock_actual", {"producto": "", "categoria": "Limpieza", "sucursal": "todas"}),
        }
        for pregunta, esperado in casos.items():
            with self.subTest(pregunta=pregunta):
                self.assertEqual(self.plan(pregunta), esperado)

    def test_pregunta_que_no_es_de_reportes(self):
        self.assertIsNone(interpretar_pregunta("hola, ¿qué puedes hacer?", HOY))
        texto, eventos = agente.responder_simulado("hola")
        self.assertEqual(eventos, [])
        self.assertIn("stock mínimo", texto)

    def test_la_respuesta_lleva_las_cifras_exactas(self):
        noviembre = lineas("2026-11-01", "2026-11-30")
        texto, eventos = agente.responder_simulado("¿Cuánto vendimos en noviembre por sucursal?")
        self.assertEqual(eventos[0]["herramienta"], "ventas_por_sucursal")
        self.assertIn(reportes.formato_bs(dinero(suma(noviembre))), texto)
        mejor = max(SUCURSALES, key=lambda s: suma(lineas("2026-11-01", "2026-11-30", sucursal=s)))
        self.assertIn(mejor, texto)
        self.assertIn(reportes.formato_bs(dinero(suma(lineas("2026-11-01", "2026-11-30", sucursal=mejor)))), texto)

        octubre = lineas("2026-10-01", "2026-10-31")
        texto, _ = agente.responder_simulado("Compara octubre con noviembre")
        self.assertIn(reportes.formato_bs(dinero(abs(suma(noviembre) - suma(octubre)))), texto)
        self.assertIn(reportes.formato_valor(porcentaje(suma(noviembre) - suma(octubre), suma(octubre)), "porcentaje"),
                      texto)

    def test_cada_herramienta_tiene_respuesta_redactada(self):
        preguntas = [
            "ventas de noviembre", "ventas por mes de 2026", "top 5 productos del último trimestre",
            "ventas por sucursal en diciembre", "mejor vendedor de 2026", "compara octubre con noviembre",
            "stock de arroz", "stock de bebidas", "productos bajo mínimo", "rotación de inventario",
            "margen de bebidas en 2026", "ventas de enero de 2025", "ventas de chocolate en 2026",
        ]
        vistos = set()
        for pregunta in preguntas:
            with self.subTest(pregunta=pregunta):
                texto, eventos = agente.responder_simulado(pregunta)
                self.assertEqual(len(eventos), 1)
                self.assertEqual(eventos[0]["tipo"], "reporte")
                self.assertGreater(len(texto), 30)
                self.assertNotIn("None", texto)
                vistos.add(eventos[0]["herramienta"])
        self.assertEqual(vistos, set(reportes.FUNCIONES))  # el modo simulado llega a las 9 herramientas


# ---------------------------------------------------------------------------
# Servidor web (en un puerto libre, modo simulado)
# ---------------------------------------------------------------------------

class PruebasDelServidor(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        # El registro de consultas de la prueba va a una carpeta temporal, no a la del proyecto.
        cls.temporal = tempfile.TemporaryDirectory()
        cls.registro_original = agente.REGISTRO_PATH
        agente.REGISTRO_PATH = Path(cls.temporal.name) / "registro_consultas.csv"
        cls.log_original = agente.Handler.log_message
        agente.Handler.log_message = lambda *args: None  # sin ruido en la salida de las pruebas
        cls.servidor = ThreadingHTTPServer(("127.0.0.1", 0), agente.Handler)
        cls.url = f"http://127.0.0.1:{cls.servidor.server_address[1]}"
        threading.Thread(target=cls.servidor.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.servidor.shutdown()
        cls.servidor.server_close()
        agente.Handler.log_message = cls.log_original
        agente.REGISTRO_PATH = cls.registro_original
        cls.temporal.cleanup()

    def post(self, ruta: str, datos: dict) -> dict:
        peticion = urllib.request.Request(self.url + ruta, data=json.dumps(datos).encode("utf-8"),
                                          headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(peticion, timeout=10) as respuesta:
            return json.loads(respuesta.read().decode("utf-8"))

    def test_pagina_y_estado(self):
        with urllib.request.urlopen(self.url + "/", timeout=10) as respuesta:
            html = respuesta.read().decode("utf-8")
        self.assertIn("Juan Luis Barrancos", html)
        with urllib.request.urlopen(self.url + "/api/estado", timeout=10) as respuesta:
            estado = json.loads(respuesta.read().decode("utf-8"))
        self.assertEqual(estado["modo"], "simulado")
        self.assertEqual(estado["datos"]["lineas_de_venta"], len(VENTAS))

    def test_chat(self):
        datos = self.post("/api/chat", {"sesion": "prueba", "mensaje": "¿Quién fue el mejor vendedor de 2026?"})
        self.assertTrue(datos["ok"])
        resultado = datos["eventos"][0]["resultado"]
        por_vendedor = {}
        for v in VENTAS:
            por_vendedor[v["vendedor"]] = por_vendedor.get(v["vendedor"], 0) + centavos(v["total"])
        mejor = max(por_vendedor, key=por_vendedor.get)
        self.assertEqual(resultado["filas"][0]["vendedor"], mejor)
        self.assertEqual(resultado["filas"][0]["total"], dinero(por_vendedor[mejor]))
        self.assertIn(mejor, datos["respuesta"])
        self.assertTrue(self.post("/api/reiniciar", {"sesion": "prueba"})["ok"])
        with open(agente.REGISTRO_PATH, newline="", encoding="utf-8") as f:
            registro = list(csv.DictReader(f))
        self.assertEqual(registro[-1]["herramienta"], "ventas_por_vendedor")
        self.assertEqual(registro[-1]["sesion"], "prueba")

    def test_peticiones_invalidas(self):
        for ruta, cuerpo, codigo in (("/api/chat", b"{no es json", 400), ("/api/chat", b'{"mensaje": "  "}', 400),
                                     ("/api/otra", b"{}", 404)):
            with self.subTest(ruta=ruta, cuerpo=cuerpo):
                peticion = urllib.request.Request(self.url + ruta, data=cuerpo)
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(peticion, timeout=10)
                self.assertEqual(error.exception.code, codigo)
                error.exception.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
