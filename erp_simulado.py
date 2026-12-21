# Copyright (c) 2026 Juan Luis Barrancos (GitHub: ChanLixs-Eng). Todos los derechos reservados.
# Muestra de portafolio. Prohibido copiar, modificar o reutilizar sin autorización escrita del autor.
# Ver el archivo LICENSE.
"""
ERP simulado (demo de portafolio).

Este módulo hace el papel del cliente de la API REST de un ERP: el resto del
proyecto solo conoce las funciones obtener_*() y nunca lee datos_erp.json
directamente. En esta demo las funciones leen un archivo con datos FICTICIOS;
en producción se reemplaza el cuerpo de cada función por la llamada HTTP al ERP
real del cliente (por ejemplo Contífico) y todo lo demás queda igual.

Los importes viajan como texto con dos decimales ("186.50"), igual que conviene
recibirlos de una API, para convertirlos a decimal.Decimal sin pasar por float.

Uso:
    python erp_simulado.py --generar    # vuelve a crear datos_erp.json (determinista)
    python erp_simulado.py              # muestra un resumen de los datos
"""

from __future__ import annotations

import json
import random
import sys
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATOS_PATH = BASE / "datos_erp.json"

_datos: dict | None = None


# ---------------------------------------------------------------------------
# Cliente del ERP (lo único que se reemplaza para conectar un ERP real)
# ---------------------------------------------------------------------------

def _cargar() -> dict:
    global _datos
    if _datos is None:
        with open(DATOS_PATH, encoding="utf-8") as f:
            _datos = json.load(f)
    return _datos


def obtener_empresa() -> dict:
    """Datos generales de la empresa. En un ERP real: la consulta de datos de la empresa."""
    return dict(_cargar()["empresa"])


def obtener_sucursales() -> list[str]:
    """Nombres de las sucursales."""
    return list(_cargar()["sucursales"])


def obtener_vendedores() -> list[dict]:
    """Vendedores con su sucursal: [{"nombre", "sucursal"}]."""
    return [dict(v) for v in _cargar()["vendedores"]]


def obtener_productos() -> list[dict]:
    """Maestro de productos: [{"codigo", "nombre", "categoria", "precio", "costo", "stock_minimo"}].

    `stock_minimo` es el mínimo que debe haber en CADA sucursal.
    """
    return [dict(p) for p in _cargar()["productos"]]


def obtener_stock() -> list[dict]:
    """Existencias actuales por producto y sucursal: [{"producto", "sucursal", "cantidad"}]."""
    return [dict(s) for s in _cargar()["stock"]]


def obtener_ventas(desde: str, hasta: str) -> list[dict]:
    """Líneas de venta entre dos fechas AAAA-MM-DD (ambas incluidas).

    Cada línea: {"id", "ticket", "fecha", "sucursal", "vendedor", "producto",
    "cantidad", "precio_unitario", "total"}. En un ERP real equivale a pedir las
    ventas o facturas filtradas por fecha (y recorrer la paginación si la hay).
    """
    # Las fechas ISO se pueden comparar como texto.
    return [dict(v) for v in _cargar()["ventas"] if desde <= v["fecha"] <= hasta]


def periodo_disponible() -> tuple[str, str]:
    """Primera y última fecha con ventas. La última es la "fecha de corte" de la demo."""
    fechas = [v["fecha"] for v in _cargar()["ventas"]]
    return min(fechas), max(fechas)


# ---------------------------------------------------------------------------
# Generador de los datos ficticios (se ejecuta una sola vez; el resultado va en el repo)
# ---------------------------------------------------------------------------

SEMILLA = 2026
PRIMER_DIA = date(2026, 1, 1)
ULTIMO_DIA = date(2026, 12, 31)

SUCURSALES = ["Cochabamba", "La Paz", "Santa Cruz"]
PESO_SUCURSAL = {"Cochabamba": 0.90, "La Paz": 1.00, "Santa Cruz": 1.30}

# (nombre, sucursal, peso relativo dentro de su sucursal)
VENDEDORES = [
    ("Carla Quispe", "Cochabamba", 5), ("Diego Rojas", "Cochabamba", 3), ("Marcelo Vargas", "Cochabamba", 4),
    ("Ana Mamani", "La Paz", 4), ("Luis Condori", "La Paz", 5), ("Paola Gutiérrez", "La Paz", 3),
    ("Rodrigo Suárez", "Santa Cruz", 4), ("Valeria Justiniano", "Santa Cruz", 6), ("Fernando Roca", "Santa Cruz", 3),
]

# (nombre, categoría, precio de lista, costo unitario, popularidad 1-10)
PRODUCTOS = [
    ("Agua mineral sin gas 2 L (pack x6)", "Bebidas", "42.50", "31.80", 9),
    ("Gaseosa sabor cola 2 L (pack x6)", "Bebidas", "66.80", "53.40", 10),
    ("Jugo de durazno 1 L (caja x12)", "Bebidas", "108.00", "84.30", 6),
    ("Energizante 473 ml (pack x6)", "Bebidas", "78.90", "58.50", 4),
    ("Refresco de limón 500 ml (pack x12)", "Bebidas", "84.60", "63.20", 5),
    ("Arroz grano largo 1 kg (fardo x10)", "Abarrotes", "95.00", "78.40", 9),
    ("Azúcar blanca 1 kg (fardo x10)", "Abarrotes", "72.50", "61.20", 8),
    ("Fideo tallarín 400 g (caja x20)", "Abarrotes", "110.40", "88.00", 7),
    ("Aceite vegetal 900 ml (caja x12)", "Abarrotes", "186.50", "158.10", 8),
    ("Harina de trigo 1 kg (fardo x10)", "Abarrotes", "68.90", "55.80", 6),
    ("Detergente en polvo 800 g (caja x12)", "Limpieza", "162.00", "124.70", 7),
    ("Lavandina 1 L (caja x12)", "Limpieza", "78.00", "54.60", 5),
    ("Jabón de lavar ropa en barra (caja x24)", "Limpieza", "96.50", "72.30", 5),
    ("Lavavajilla líquido 500 ml (caja x12)", "Limpieza", "114.80", "85.50", 4),
    ("Limpiador multiuso 900 ml (caja x12)", "Limpieza", "132.40", "97.70", 3),
    ("Papas fritas 150 g (caja x24)", "Snacks", "168.00", "122.60", 7),
    ("Galletas de vainilla 200 g (caja x24)", "Snacks", "120.50", "90.00", 6),
    ("Maní salado 100 g (caja x30)", "Snacks", "135.90", "97.20", 4),
    ("Chocolate en barra 90 g (caja x24)", "Snacks", "204.00", "153.00", 5),
    ("Caramelos surtidos 500 g (caja x12)", "Snacks", "90.80", "64.80", 3),
    ("Jabón de tocador 110 g (caja x48)", "Cuidado personal", "172.80", "129.60", 5),
    ("Champú 400 ml (caja x12)", "Cuidado personal", "228.00", "168.70", 4),
    ("Pasta dental 90 g (caja x24)", "Cuidado personal", "216.50", "166.30", 6),
    ("Papel higiénico doble hoja (fardo x12)", "Cuidado personal", "148.00", "118.40", 8),
    ("Desodorante en barra 50 g (caja x12)", "Cuidado personal", "198.60", "142.60", 3),
]

# Estacionalidad: más movimiento a fin de año; las bebidas suben en los meses cálidos.
FACTOR_MES = [0.85, 0.80, 0.90, 0.95, 1.00, 1.00, 1.05, 1.00, 1.05, 1.10, 1.20, 1.45]
MESES_CALIDOS = {1, 2, 9, 10, 11, 12}

CANTIDADES = [1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 24, 30, 40]
PESO_CANTIDADES = [10, 14, 12, 10, 9, 9, 7, 8, 6, 4, 4, 3, 2, 2]
CANTIDAD_MAYORISTA = 24            # desde esta cantidad se aplica el descuento
DESCUENTO_MAYORISTA = Decimal("0.95")
DOS_DECIMALES = Decimal("0.01")


def generar_datos() -> dict:
    """Crea el conjunto de datos ficticio. Con la misma semilla el resultado es siempre el mismo."""
    rnd = random.Random(SEMILLA)

    productos = []
    for i, (nombre, categoria, precio, costo, popularidad) in enumerate(PRODUCTOS, start=1):
        productos.append({
            "codigo": f"P{i:03d}", "nombre": nombre, "categoria": categoria,
            "precio": precio, "costo": costo, "stock_minimo": 20 + 5 * popularidad,
        })
    popularidad = {p["codigo"]: PRODUCTOS[i][4] for i, p in enumerate(productos)}

    vendedores_de = {s: [(n, peso) for n, suc, peso in VENDEDORES if suc == s] for s in SUCURSALES}

    ventas: list[dict] = []
    n_ticket = 0
    dia = PRIMER_DIA
    while dia <= ULTIMO_DIA:
        if dia.weekday() != 6:  # los domingos no se atiende
            pesos_producto = [
                popularidad[p["codigo"]] * (1.3 if p["categoria"] == "Bebidas" and dia.month in MESES_CALIDOS else 1.0)
                for p in productos
            ]
            for sucursal in SUCURSALES:
                esperado = 1.15 * PESO_SUCURSAL[sucursal] * FACTOR_MES[dia.month - 1]
                n_tickets = int(esperado) + (1 if rnd.random() < esperado - int(esperado) else 0)
                for _ in range(n_tickets):
                    n_ticket += 1
                    nombres, pesos = zip(*vendedores_de[sucursal])
                    vendedor = rnd.choices(nombres, weights=pesos)[0]
                    n_lineas = rnd.choices([1, 2, 3, 4], weights=[35, 35, 20, 10])[0]
                    elegidos: list[dict] = []
                    while len(elegidos) < n_lineas:
                        p = rnd.choices(productos, weights=pesos_producto)[0]
                        if p not in elegidos:
                            elegidos.append(p)
                    for p in elegidos:
                        cantidad = rnd.choices(CANTIDADES, weights=PESO_CANTIDADES)[0]
                        precio = Decimal(p["precio"])
                        if cantidad >= CANTIDAD_MAYORISTA:
                            precio = (precio * DESCUENTO_MAYORISTA).quantize(DOS_DECIMALES, ROUND_HALF_UP)
                        ventas.append({
                            "id": len(ventas) + 1,
                            "ticket": f"T-{n_ticket:05d}",
                            "fecha": dia.isoformat(),
                            "sucursal": sucursal,
                            "vendedor": vendedor,
                            "producto": p["codigo"],
                            "cantidad": cantidad,
                            "precio_unitario": format(precio, ".2f"),
                            "total": format(precio * cantidad, ".2f"),
                        })
        dia += timedelta(days=1)

    stock = []
    for p in productos:
        for sucursal in SUCURSALES:
            minimo = p["stock_minimo"]
            stock.append({
                "producto": p["codigo"], "sucursal": sucursal,
                "cantidad": rnd.randint(int(minimo * 0.7), minimo * 4),
            })

    return {
        "empresa": {
            "nombre": "Distribuidora Valle Alto",
            "rubro": "distribuidora mayorista de productos de consumo masivo",
            "pais": "Bolivia",
            "moneda": "Bs",
            "aviso": "Empresa, personas, productos y cifras ficticios, generados para esta demostración.",
        },
        "sucursales": SUCURSALES,
        "vendedores": [{"nombre": n, "sucursal": s} for n, s, _ in VENDEDORES],
        "productos": productos,
        "stock": stock,
        "ventas": ventas,
    }


def guardar_datos(datos: dict, ruta: Path = DATOS_PATH) -> None:
    """Escribe el JSON con una línea por registro, para que sea fácil de revisar."""
    def lista(filas: list) -> str:
        return "[\n" + ",\n".join("    " + json.dumps(f, ensure_ascii=False) for f in filas) + "\n  ]"

    partes = [
        '  "empresa": ' + json.dumps(datos["empresa"], ensure_ascii=False, indent=2).replace("\n", "\n  "),
        '  "sucursales": ' + json.dumps(datos["sucursales"], ensure_ascii=False),
    ]
    for clave in ("vendedores", "productos", "stock", "ventas"):
        partes.append(f'  "{clave}": ' + lista(datos[clave]))
    with open(ruta, "w", encoding="utf-8", newline="\n") as f:
        f.write("{\n" + ",\n".join(partes) + "\n}\n")


def main() -> None:
    global _datos
    if "--generar" in sys.argv:
        guardar_datos(generar_datos())
        _datos = None
        print(f"Datos ficticios generados en {DATOS_PATH.name}")
    desde, hasta = periodo_disponible()
    ventas = obtener_ventas(desde, hasta)
    print(f"{obtener_empresa()['nombre']} (datos ficticios)")
    print(f"Ventas: {len(ventas)} líneas en {len({v['ticket'] for v in ventas})} tickets, del {desde} al {hasta}")
    print(f"Productos: {len(obtener_productos())} | Sucursales: {len(obtener_sucursales())} | "
          f"Vendedores: {len(obtener_vendedores())}")


if __name__ == "__main__":
    main()
