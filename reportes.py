# Copyright (c) 2026 Juan Luis Barrancos (GitHub: ChanLixs-Eng). Todos los derechos reservados.
# Muestra de portafolio. Prohibido copiar, modificar o reutilizar sin autorización escrita del autor.
# Ver el archivo LICENSE.
"""
Reportes de ventas e inventario (las "herramientas" del agente).

Principio de diseño: el modelo de lenguaje NUNCA hace aritmética. Solo elige qué
reporte pedir y redacta la respuesta. Cada suma, promedio, porcentaje y
comparación se calcula aquí, en Python, con decimal.Decimal (sin float), y el
resultado lleva las cifras exactas.

Todos los reportes devuelven la misma estructura:
    {"reporte", "titulo", "periodo", "filtros", "avisos",
     "columnas": [{"clave", "titulo", "tipo"}], "filas": [{...}],
     "totales": {...}, "campos_totales": [{"clave", "titulo", "tipo"}],
     "grafico": {"etiqueta", "valor", "titulo"} | None}

Tipos de dato: "texto", "entero", "moneda" (texto con 2 decimales, p. ej.
"1234.50"), "porcentaje" (texto con 2 decimales), "decimal" (texto). Un valor
None significa "no aplica" (por ejemplo, variación contra un período sin ventas).
"""

from __future__ import annotations

import calendar
import json
import unicodedata
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import erp_simulado as erp

DOS = Decimal("0.01")
UNO = Decimal("0.1")
CERO = Decimal("0")
TODAS = "todas"
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]

SUCURSALES = erp.obtener_sucursales()
CATEGORIAS = sorted({p["categoria"] for p in erp.obtener_productos()})


# ---------------------------------------------------------------------------
# Utilidades: texto, fechas y redondeo
# ---------------------------------------------------------------------------

def normalizar(texto: str) -> str:
    """Minúsculas y sin tildes, para comparar textos escritos por personas."""
    sin_tildes = unicodedata.normalize("NFD", str(texto).lower())
    return "".join(c for c in sin_tildes if unicodedata.category(c) != "Mn").strip()


def _fecha(texto: str) -> date:
    try:
        return date.fromisoformat(str(texto).strip())
    except ValueError:
        raise ValueError(f"Fecha inválida: {texto!r}. Usa el formato AAAA-MM-DD.") from None


def _periodo(desde: str, hasta: str) -> tuple[date, date]:
    d, h = _fecha(desde), _fecha(hasta)
    if d > h:
        raise ValueError(f"El período está al revés: {desde} es posterior a {hasta}.")
    return d, h


def fin_de_mes(anio: int, mes: int) -> date:
    return date(anio, mes, calendar.monthrange(anio, mes)[1])


def etiqueta_periodo(desde: date, hasta: date) -> str:
    """Nombre legible de un período: "noviembre de 2026", "2026", "1 al 15 de marzo de 2026"..."""
    def dia(f: date) -> str:
        return f"{f.day} de {MESES[f.month - 1]} de {f.year}"

    if desde == hasta:
        return dia(desde)
    meses_completos = desde.day == 1 and hasta == fin_de_mes(hasta.year, hasta.month)
    if meses_completos and desde.year == hasta.year:
        if desde.month == 1 and hasta.month == 12:
            return str(desde.year)
        if desde.month == hasta.month:
            return f"{MESES[desde.month - 1]} de {desde.year}"
        return f"{MESES[desde.month - 1]} a {MESES[hasta.month - 1]} de {desde.year}"
    if meses_completos:
        return f"{MESES[desde.month - 1]} de {desde.year} a {MESES[hasta.month - 1]} de {hasta.year}"
    if (desde.year, desde.month) == (hasta.year, hasta.month):
        return f"{desde.day} al {hasta.day} de {MESES[desde.month - 1]} de {desde.year}"
    if desde.year == hasta.year:
        return f"{desde.day} de {MESES[desde.month - 1]} al {dia(hasta)}"
    return f"{dia(desde)} al {dia(hasta)}"


def con_preposicion(etiqueta: str) -> str:
    """"noviembre de 2026" -> "de noviembre de 2026"; "1 al 15 de marzo..." -> "del 1 al 15 de marzo..."."""
    return ("del " if etiqueta[0].isdigit() and len(etiqueta) > 4 else "de ") + etiqueta


def _redondear(valor: Decimal, paso: Decimal = DOS) -> str:
    """Redondeo comercial (la mitad hacia arriba) y texto exacto, sin notación científica ni "-0.00"."""
    return format(valor.quantize(paso, ROUND_HALF_UP) + 0, "f")


def _dinero(valor: Decimal) -> str:
    return _redondear(valor)


def _porcentaje(parte: Decimal, total: Decimal) -> str | None:
    """parte / total x 100 con dos decimales; None si el total es cero."""
    if total == 0:
        return None
    return _redondear(Decimal(parte) * 100 / Decimal(total))


def _cociente(numerador, denominador, paso: Decimal = DOS) -> str | None:
    if denominador == 0:
        return None
    return _redondear(Decimal(numerador) / Decimal(denominador), paso)


def formato_numero(valor, decimales: int = 2) -> str:
    """Número con separador de miles y coma decimal: 1234567.5 -> "1.234.567,50"."""
    d = Decimal(str(valor)).quantize(Decimal(1).scaleb(-decimales), ROUND_HALF_UP)
    return f"{d:,.{decimales}f}".replace(",", "#").replace(".", ",").replace("#", ".")


def formato_bs(valor) -> str:
    return "Bs " + formato_numero(valor, 2)


def formato_valor(valor, tipo: str) -> str:
    """Texto listo para mostrar según el tipo de dato de la columna."""
    if valor is None:
        return "no aplica"
    if tipo == "moneda":
        return formato_bs(valor)
    if tipo == "porcentaje":
        return formato_numero(valor, 2) + " %"
    if tipo == "decimal":
        return formato_numero(valor, len(str(valor).partition(".")[2]))
    if tipo == "entero":
        return formato_numero(valor, 0)
    return str(valor)


# ---------------------------------------------------------------------------
# Acceso a los datos del ERP y filtros comunes
# ---------------------------------------------------------------------------

def _validar_sucursal(sucursal: str) -> str:
    if normalizar(sucursal) in ("", TODAS, "todos"):
        return TODAS
    for s in SUCURSALES:
        if normalizar(s) == normalizar(sucursal):
            return s
    raise ValueError(f"Sucursal desconocida: {sucursal!r}. Opciones: {', '.join(SUCURSALES)} o 'todas'.")


def _validar_categoria(categoria: str) -> str:
    if normalizar(categoria) in ("", TODAS, "todos"):
        return TODAS
    for c in CATEGORIAS:
        if normalizar(c) == normalizar(categoria):
            return c
    raise ValueError(f"Categoría desconocida: {categoria!r}. Opciones: {', '.join(CATEGORIAS)} o 'todas'.")


def _productos(producto: str = "", categoria: str = TODAS) -> dict[str, dict]:
    """Productos que cumplen los filtros, por código. `producto` busca en el código o el nombre."""
    buscado = normalizar(producto)
    if buscado in (TODAS, "todos"):
        buscado = ""
    elegidos = {}
    for p in erp.obtener_productos():
        if categoria != TODAS and p["categoria"] != categoria:
            continue
        if buscado and buscado != normalizar(p["codigo"]) and buscado not in normalizar(p["nombre"]):
            continue
        elegidos[p["codigo"]] = p
    return elegidos


def _ventas(desde: date, hasta: date, sucursal: str = TODAS, codigos=None) -> list[dict]:
    """Líneas de venta del período con el total ya convertido a Decimal."""
    lineas = []
    for v in erp.obtener_ventas(desde.isoformat(), hasta.isoformat()):
        if sucursal != TODAS and v["sucursal"] != sucursal:
            continue
        if codigos is not None and v["producto"] not in codigos:
            continue
        v["total"] = Decimal(v["total"])
        lineas.append(v)
    return lineas


def _resumen(lineas: list[dict]) -> dict:
    """Total, unidades, tickets y ticket promedio de un grupo de líneas."""
    total = sum((v["total"] for v in lineas), CERO)
    tickets = len({v["ticket"] for v in lineas})
    return {
        "total": _dinero(total),
        "unidades": sum(v["cantidad"] for v in lineas),
        "tickets": tickets,
        "ticket_promedio": _cociente(total, tickets),
    }


def _stock(sucursal: str = TODAS) -> dict[str, dict[str, int]]:
    """Existencias por código de producto y sucursal."""
    existencias: dict[str, dict[str, int]] = {}
    for s in erp.obtener_stock():
        if sucursal != TODAS and s["sucursal"] != sucursal:
            continue
        existencias.setdefault(s["producto"], {})[s["sucursal"]] = s["cantidad"]
    return existencias


def _avisos_cobertura(*periodos: tuple[date, date]) -> list[str]:
    primero, ultimo = (date.fromisoformat(f) for f in erp.periodo_disponible())
    for desde, hasta in periodos:
        if desde < primero or hasta > ultimo:
            return [f"Los datos disponibles van del {primero.isoformat()} al {ultimo.isoformat()}; "
                    "fuera de ese rango no hay ventas registradas."]
    return []


def _col(clave: str, titulo: str, tipo: str = "texto") -> dict:
    return {"clave": clave, "titulo": titulo, "tipo": tipo}


def _filtros(**filtros) -> dict:
    """Solo los filtros que de verdad se aplicaron."""
    return {k: v for k, v in filtros.items() if v not in ("", TODAS, None)}


def _resultado(reporte, titulo, columnas, filas, totales, campos_totales, *,
               periodo=None, filtros=None, grafico=None, avisos=None) -> dict:
    return {
        "reporte": reporte, "titulo": titulo, "periodo": periodo, "filtros": filtros or {},
        "avisos": avisos or [], "columnas": columnas, "filas": filas,
        "totales": totales, "campos_totales": campos_totales, "grafico": grafico,
    }


def _texto_periodo(desde: date, hasta: date) -> dict:
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "etiqueta": etiqueta_periodo(desde, hasta)}


COLUMNAS_RESUMEN = [
    _col("total", "Ventas (Bs)", "moneda"), _col("unidades", "Unidades", "entero"),
    _col("tickets", "Tickets", "entero"), _col("ticket_promedio", "Ticket promedio (Bs)", "moneda"),
]


# ---------------------------------------------------------------------------
# Reportes de ventas
# ---------------------------------------------------------------------------

def ventas_por_periodo(desde: str, hasta: str, sucursal: str = TODAS, por_mes: bool = False) -> dict:
    """Total vendido, unidades, tickets y ticket promedio de un período (opcional: mes por mes)."""
    d, h = _periodo(desde, hasta)
    sucursal = _validar_sucursal(sucursal)
    lineas = _ventas(d, h, sucursal)
    totales = _resumen(lineas)
    totales["lineas"] = len(lineas)
    campos = COLUMNAS_RESUMEN + [_col("lineas", "Líneas de venta", "entero")]

    filas = []
    if por_mes:
        anio, mes = d.year, d.month
        while (anio, mes) <= (h.year, h.month):
            ini, fin = max(d, date(anio, mes, 1)), min(h, fin_de_mes(anio, mes))
            fila = {"periodo": f"{MESES[mes - 1]} {anio}", "desde": ini.isoformat(), "hasta": fin.isoformat()}
            fila.update(_resumen([v for v in lineas if ini.isoformat() <= v["fecha"] <= fin.isoformat()]))
            filas.append(fila)
            anio, mes = (anio + 1, 1) if mes == 12 else (anio, mes + 1)
        mejor = max(filas, key=lambda f: Decimal(f["total"]))
        totales["promedio_mensual"] = _cociente(Decimal(totales["total"]), len(filas))
        totales["mejor_mes"] = mejor["periodo"]
        totales["ventas_mejor_mes"] = mejor["total"]
        campos = campos + [_col("promedio_mensual", "Promedio mensual (Bs)", "moneda"),
                           _col("mejor_mes", "Mejor mes"), _col("ventas_mejor_mes", "Ventas del mejor mes (Bs)", "moneda")]
    else:
        fila = {"periodo": etiqueta_periodo(d, h), "desde": d.isoformat(), "hasta": h.isoformat()}
        fila.update({k: totales[k] for k in ("total", "unidades", "tickets", "ticket_promedio")})
        filas.append(fila)

    return _resultado(
        "ventas_por_periodo", "Ventas por mes" if por_mes else "Ventas del período",
        [_col("periodo", "Mes" if por_mes else "Período")] + COLUMNAS_RESUMEN, filas, totales, campos,
        periodo=_texto_periodo(d, h), filtros=_filtros(sucursal=sucursal),
        grafico={"etiqueta": "periodo", "valor": "total", "titulo": "Ventas por mes (Bs)"} if por_mes else None,
        avisos=_avisos_cobertura((d, h)),
    )


def ventas_por_producto(desde: str, hasta: str, top_n: int = 10, categoria: str = TODAS,
                        sucursal: str = TODAS, producto: str = "", ordenar_por: str = "total") -> dict:
    """Ranking de productos por ventas (Bs) o por unidades. top_n = 0 lista todos."""
    d, h = _periodo(desde, hasta)
    sucursal, categoria = _validar_sucursal(sucursal), _validar_categoria(categoria)
    if ordenar_por not in ("total", "unidades"):
        raise ValueError("ordenar_por debe ser 'total' o 'unidades'.")
    productos = _productos(producto, categoria)
    lineas = _ventas(d, h, sucursal, productos)

    por_codigo: dict[str, list[dict]] = {}
    for v in lineas:
        por_codigo.setdefault(v["producto"], []).append(v)
    general = sum((v["total"] for v in lineas), CERO)

    filas = []
    for codigo, grupo in por_codigo.items():
        total = sum((v["total"] for v in grupo), CERO)
        filas.append({
            "codigo": codigo, "producto": productos[codigo]["nombre"], "categoria": productos[codigo]["categoria"],
            "unidades": sum(v["cantidad"] for v in grupo), "total": _dinero(total),
            "participacion_pct": _porcentaje(total, general),
        })
    filas.sort(key=lambda f: (-(Decimal(f["total"]) if ordenar_por == "total" else f["unidades"]), f["codigo"]))
    con_ventas = len(filas)
    if top_n and top_n > 0:
        filas = filas[:top_n]
    for i, fila in enumerate(filas, start=1):
        fila["posicion"] = i

    listado = sum((Decimal(f["total"]) for f in filas), CERO)
    totales = {
        "total": _dinero(general), "unidades": sum(v["cantidad"] for v in lineas),
        "productos_con_ventas": con_ventas, "productos_listados": len(filas),
        "total_listado": _dinero(listado), "participacion_listado_pct": _porcentaje(listado, general),
    }
    campos = [
        _col("total", "Ventas de todos los productos del filtro (Bs)", "moneda"),
        _col("unidades", "Unidades de todos los productos del filtro", "entero"),
        _col("productos_con_ventas", "Productos con ventas", "entero"),
        _col("productos_listados", "Productos listados", "entero"),
        _col("total_listado", "Ventas de los productos listados (Bs)", "moneda"),
        _col("participacion_listado_pct", "Participación de los listados", "porcentaje"),
    ]
    medida = "unidades" if ordenar_por == "unidades" else "ventas"
    titulo = f"Top {len(filas)} de productos por {medida}" if con_ventas > len(filas) else f"Productos por {medida}"
    return _resultado(
        "ventas_por_producto", titulo,
        [_col("posicion", "N.º", "entero"), _col("codigo", "Código"), _col("producto", "Producto"),
         _col("categoria", "Categoría"), _col("unidades", "Unidades", "entero"),
         _col("total", "Ventas (Bs)", "moneda"), _col("participacion_pct", "% de las ventas", "porcentaje")],
        filas, totales, campos, periodo=_texto_periodo(d, h),
        filtros=_filtros(categoria=categoria, sucursal=sucursal, producto=producto),
        grafico={"etiqueta": "producto", "valor": ordenar_por,
                 "titulo": "Unidades vendidas por producto" if ordenar_por == "unidades" else "Ventas por producto (Bs)"},
        avisos=_avisos_cobertura((d, h)),
    )


def ventas_por_sucursal(desde: str, hasta: str) -> dict:
    """Ventas de cada sucursal y su participación en el total."""
    d, h = _periodo(desde, hasta)
    lineas = _ventas(d, h)
    totales = _resumen(lineas)
    general = Decimal(totales["total"])
    filas = []
    for sucursal in SUCURSALES:
        fila = {"sucursal": sucursal}
        fila.update(_resumen([v for v in lineas if v["sucursal"] == sucursal]))
        fila["participacion_pct"] = _porcentaje(Decimal(fila["total"]), general)
        filas.append(fila)
    filas.sort(key=lambda f: (-Decimal(f["total"]), f["sucursal"]))
    return _resultado(
        "ventas_por_sucursal", "Ventas por sucursal",
        [_col("sucursal", "Sucursal")] + COLUMNAS_RESUMEN + [_col("participacion_pct", "% de las ventas", "porcentaje")],
        filas, totales, COLUMNAS_RESUMEN, periodo=_texto_periodo(d, h),
        grafico={"etiqueta": "sucursal", "valor": "total", "titulo": "Ventas por sucursal (Bs)"},
        avisos=_avisos_cobertura((d, h)),
    )


def ventas_por_vendedor(desde: str, hasta: str, sucursal: str = TODAS) -> dict:
    """Ranking de vendedores por ventas."""
    d, h = _periodo(desde, hasta)
    sucursal = _validar_sucursal(sucursal)
    lineas = _ventas(d, h, sucursal)
    totales = _resumen(lineas)
    general = Decimal(totales["total"])
    filas = []
    for vendedor in erp.obtener_vendedores():
        if sucursal != TODAS and vendedor["sucursal"] != sucursal:
            continue
        fila = {"vendedor": vendedor["nombre"], "sucursal": vendedor["sucursal"]}
        fila.update(_resumen([v for v in lineas if v["vendedor"] == vendedor["nombre"]]))
        fila["participacion_pct"] = _porcentaje(Decimal(fila["total"]), general)
        filas.append(fila)
    filas.sort(key=lambda f: (-Decimal(f["total"]), f["vendedor"]))
    for i, fila in enumerate(filas, start=1):
        fila["posicion"] = i
    return _resultado(
        "ventas_por_vendedor", "Ventas por vendedor",
        [_col("posicion", "N.º", "entero"), _col("vendedor", "Vendedor"), _col("sucursal", "Sucursal")]
        + COLUMNAS_RESUMEN + [_col("participacion_pct", "% de las ventas", "porcentaje")],
        filas, totales, COLUMNAS_RESUMEN, periodo=_texto_periodo(d, h), filtros=_filtros(sucursal=sucursal),
        grafico={"etiqueta": "vendedor", "valor": "total", "titulo": "Ventas por vendedor (Bs)"},
        avisos=_avisos_cobertura((d, h)),
    )


def comparar_periodos(desde_a: str, hasta_a: str, desde_b: str, hasta_b: str, sucursal: str = TODAS) -> dict:
    """Compara el período B contra el período A: diferencia y variación porcentual (B respecto de A)."""
    da, ha = _periodo(desde_a, hasta_a)
    db, hb = _periodo(desde_b, hasta_b)
    sucursal = _validar_sucursal(sucursal)
    filas = []
    for letra, (d, h) in (("A", (da, ha)), ("B", (db, hb))):
        fila = {"periodo": f"{letra}: {etiqueta_periodo(d, h)}", "desde": d.isoformat(), "hasta": h.isoformat()}
        fila.update(_resumen(_ventas(d, h, sucursal)))
        filas.append(fila)
    a, b = filas
    dif_total = Decimal(b["total"]) - Decimal(a["total"])
    dif_unidades = b["unidades"] - a["unidades"]
    dif_tickets = b["tickets"] - a["tickets"]
    hay_promedios = a["ticket_promedio"] is not None and b["ticket_promedio"] is not None
    totales = {
        "diferencia_total": _dinero(dif_total),
        "variacion_total_pct": _porcentaje(dif_total, Decimal(a["total"])),
        "diferencia_unidades": dif_unidades,
        "variacion_unidades_pct": _porcentaje(Decimal(dif_unidades), Decimal(a["unidades"])),
        "diferencia_tickets": dif_tickets,
        "variacion_tickets_pct": _porcentaje(Decimal(dif_tickets), Decimal(a["tickets"])),
        "diferencia_ticket_promedio": (
            _dinero(Decimal(b["ticket_promedio"]) - Decimal(a["ticket_promedio"])) if hay_promedios else None),
    }
    campos = [
        _col("diferencia_total", "Diferencia de ventas, B menos A (Bs)", "moneda"),
        _col("variacion_total_pct", "Variación de ventas", "porcentaje"),
        _col("diferencia_unidades", "Diferencia de unidades", "entero"),
        _col("variacion_unidades_pct", "Variación de unidades", "porcentaje"),
        _col("diferencia_tickets", "Diferencia de tickets", "entero"),
        _col("variacion_tickets_pct", "Variación de tickets", "porcentaje"),
        _col("diferencia_ticket_promedio", "Diferencia de ticket promedio (Bs)", "moneda"),
    ]
    return _resultado(
        "comparar_periodos", "Comparación de períodos",
        [_col("periodo", "Período"), _col("desde", "Desde"), _col("hasta", "Hasta")] + COLUMNAS_RESUMEN,
        filas, totales, campos,
        periodo={"a": _texto_periodo(da, ha), "b": _texto_periodo(db, hb)}, filtros=_filtros(sucursal=sucursal),
        grafico={"etiqueta": "periodo", "valor": "total", "titulo": "Ventas de cada período (Bs)"},
        avisos=_avisos_cobertura((da, ha), (db, hb)),
    )


# ---------------------------------------------------------------------------
# Reportes de inventario y margen
# ---------------------------------------------------------------------------

def stock_actual(producto: str = "", categoria: str = TODAS, sucursal: str = TODAS) -> dict:
    """Existencias actuales por producto, con su valor al costo."""
    sucursal, categoria = _validar_sucursal(sucursal), _validar_categoria(categoria)
    productos = _productos(producto, categoria)
    existencias = _stock(sucursal)
    sucursales = SUCURSALES if sucursal == TODAS else [sucursal]

    filas, valor_total = [], CERO
    for codigo, p in productos.items():
        por_sucursal = {s: existencias.get(codigo, {}).get(s, 0) for s in sucursales}
        unidades = sum(por_sucursal.values())
        valor = unidades * Decimal(p["costo"])
        valor_total += valor
        fila = {"codigo": codigo, "producto": p["nombre"], "categoria": p["categoria"]}
        if sucursal == TODAS:
            fila.update(por_sucursal)
        fila.update({"stock": unidades, "minimo_por_sucursal": p["stock_minimo"], "valor_costo": _dinero(valor)})
        filas.append(fila)
    filas.sort(key=lambda f: f["codigo"])

    columnas = [_col("codigo", "Código"), _col("producto", "Producto"), _col("categoria", "Categoría")]
    if sucursal == TODAS:
        columnas += [_col(s, s, "entero") for s in SUCURSALES]
    columnas += [_col("stock", "Stock total" if sucursal == TODAS else "Stock", "entero"),
                 _col("minimo_por_sucursal", "Mínimo por sucursal", "entero"),
                 _col("valor_costo", "Valor al costo (Bs)", "moneda")]
    totales = {"productos": len(filas), "unidades": sum(f["stock"] for f in filas), "valor_costo": _dinero(valor_total)}
    return _resultado(
        "stock_actual", "Stock actual", columnas, filas, totales,
        [_col("productos", "Productos", "entero"), _col("unidades", "Unidades en stock", "entero"),
         _col("valor_costo", "Valor del stock al costo (Bs)", "moneda")],
        filtros=_filtros(producto=producto, categoria=categoria, sucursal=sucursal),
        grafico={"etiqueta": "producto", "valor": "stock", "titulo": "Unidades en stock por producto"},
    )


def productos_bajo_minimo(sucursal: str = TODAS, categoria: str = TODAS) -> dict:
    """Productos cuyo stock en una sucursal está por debajo del mínimo definido para cada sucursal."""
    sucursal, categoria = _validar_sucursal(sucursal), _validar_categoria(categoria)
    productos = _productos("", categoria)
    filas, costo_reposicion = [], CERO
    for codigo, por_sucursal in _stock(sucursal).items():
        p = productos.get(codigo)
        if p is None:
            continue
        for nombre_sucursal, cantidad in por_sucursal.items():
            if cantidad < p["stock_minimo"]:
                faltante = p["stock_minimo"] - cantidad
                costo_reposicion += faltante * Decimal(p["costo"])
                filas.append({
                    "codigo": codigo, "producto": p["nombre"], "categoria": p["categoria"],
                    "sucursal": nombre_sucursal, "stock": cantidad, "stock_minimo": p["stock_minimo"],
                    "faltante": faltante, "caso": f"{nombre_sucursal} · {p['nombre']}",
                })
    filas.sort(key=lambda f: (-f["faltante"], f["codigo"], f["sucursal"]))
    totales = {
        "casos": len(filas), "productos_distintos": len({f["codigo"] for f in filas}),
        "unidades_faltantes": sum(f["faltante"] for f in filas), "costo_reposicion": _dinero(costo_reposicion),
    }
    return _resultado(
        "productos_bajo_minimo", "Productos por debajo del stock mínimo",
        [_col("codigo", "Código"), _col("producto", "Producto"), _col("categoria", "Categoría"),
         _col("sucursal", "Sucursal"), _col("stock", "Stock", "entero"),
         _col("stock_minimo", "Mínimo", "entero"), _col("faltante", "Faltante", "entero")],
        filas, totales,
        [_col("casos", "Casos (producto y sucursal)", "entero"),
         _col("productos_distintos", "Productos distintos", "entero"),
         _col("unidades_faltantes", "Unidades para llegar al mínimo", "entero"),
         _col("costo_reposicion", "Costo de reponer hasta el mínimo (Bs)", "moneda")],
        filtros=_filtros(sucursal=sucursal, categoria=categoria),
        grafico={"etiqueta": "caso", "valor": "faltante", "titulo": "Unidades faltantes para llegar al mínimo"},
    )


def rotacion_de_inventario(desde: str, hasta: str, categoria: str = TODAS,
                           sucursal: str = TODAS, producto: str = "") -> dict:
    """Unidades vendidas en el período frente al stock actual, y días de cobertura al ritmo de venta del período."""
    d, h = _periodo(desde, hasta)
    sucursal, categoria = _validar_sucursal(sucursal), _validar_categoria(categoria)
    productos = _productos(producto, categoria)
    existencias = _stock(sucursal)
    dias = (h - d).days + 1
    vendidas: dict[str, int] = {}
    for v in _ventas(d, h, sucursal, productos):
        vendidas[v["producto"]] = vendidas.get(v["producto"], 0) + v["cantidad"]

    filas = []
    for codigo, p in productos.items():
        unidades = vendidas.get(codigo, 0)
        stock = sum(existencias.get(codigo, {}).values())
        filas.append({
            "codigo": codigo, "producto": p["nombre"], "categoria": p["categoria"],
            "unidades_vendidas": unidades, "stock": stock,
            "venta_diaria": _cociente(unidades, dias),
            "rotacion": _cociente(unidades, stock),
            "dias_cobertura": _cociente(stock * dias, unidades, UNO),
        })
    # Primero los que se agotan antes; al final los que no tuvieron ventas.
    filas.sort(key=lambda f: (f["dias_cobertura"] is None, Decimal(f["dias_cobertura"] or 0), f["codigo"]))

    total_vendidas = sum(f["unidades_vendidas"] for f in filas)
    total_stock = sum(f["stock"] for f in filas)
    totales = {
        "dias_periodo": dias, "unidades_vendidas": total_vendidas, "stock": total_stock,
        "venta_diaria": _cociente(total_vendidas, dias),
        "rotacion": _cociente(total_vendidas, total_stock),
        "dias_cobertura": _cociente(total_stock * dias, total_vendidas, UNO),
    }
    return _resultado(
        "rotacion_de_inventario", "Rotación de inventario",
        [_col("codigo", "Código"), _col("producto", "Producto"), _col("categoria", "Categoría"),
         _col("unidades_vendidas", "Unidades vendidas", "entero"), _col("stock", "Stock actual", "entero"),
         _col("venta_diaria", "Venta diaria promedio", "decimal"),
         _col("rotacion", "Rotación (vendidas / stock)", "decimal"),
         _col("dias_cobertura", "Días de cobertura", "decimal")],
        filas, totales,
        [_col("dias_periodo", "Días del período", "entero"), _col("unidades_vendidas", "Unidades vendidas", "entero"),
         _col("stock", "Stock actual", "entero"), _col("venta_diaria", "Venta diaria promedio", "decimal"),
         _col("rotacion", "Rotación (vendidas / stock)", "decimal"),
         _col("dias_cobertura", "Días de cobertura", "decimal")],
        periodo=_texto_periodo(d, h), filtros=_filtros(categoria=categoria, sucursal=sucursal, producto=producto),
        grafico={"etiqueta": "producto", "valor": "dias_cobertura",
                 "titulo": "Días de cobertura (primero los que se agotan antes)"},
        avisos=_avisos_cobertura((d, h)),
    )


def margen_por_producto(desde: str, hasta: str, categoria: str = TODAS,
                        sucursal: str = TODAS, producto: str = "") -> dict:
    """Ingresos, costo y margen bruto por producto. El costo es el costo unitario actual del maestro."""
    d, h = _periodo(desde, hasta)
    sucursal, categoria = _validar_sucursal(sucursal), _validar_categoria(categoria)
    productos = _productos(producto, categoria)
    acumulado: dict[str, list] = {}
    for v in _ventas(d, h, sucursal, productos):
        fila = acumulado.setdefault(v["producto"], [0, CERO])
        fila[0] += v["cantidad"]
        fila[1] += v["total"]

    filas, t_unidades, t_ingresos, t_costo = [], 0, CERO, CERO
    for codigo, (unidades, ingresos) in acumulado.items():
        costo = unidades * Decimal(productos[codigo]["costo"])
        t_unidades, t_ingresos, t_costo = t_unidades + unidades, t_ingresos + ingresos, t_costo + costo
        filas.append({
            "codigo": codigo, "producto": productos[codigo]["nombre"], "categoria": productos[codigo]["categoria"],
            "unidades": unidades, "ingresos": _dinero(ingresos), "costo": _dinero(costo),
            "margen": _dinero(ingresos - costo), "margen_pct": _porcentaje(ingresos - costo, ingresos),
        })
    filas.sort(key=lambda f: (-Decimal(f["margen"]), f["codigo"]))
    totales = {
        "productos": len(filas), "unidades": t_unidades, "ingresos": _dinero(t_ingresos), "costo": _dinero(t_costo),
        "margen": _dinero(t_ingresos - t_costo), "margen_pct": _porcentaje(t_ingresos - t_costo, t_ingresos),
    }
    return _resultado(
        "margen_por_producto", "Margen por producto",
        [_col("codigo", "Código"), _col("producto", "Producto"), _col("categoria", "Categoría"),
         _col("unidades", "Unidades", "entero"), _col("ingresos", "Ingresos (Bs)", "moneda"),
         _col("costo", "Costo (Bs)", "moneda"), _col("margen", "Margen bruto (Bs)", "moneda"),
         _col("margen_pct", "Margen %", "porcentaje")],
        filas, totales,
        [_col("productos", "Productos con ventas", "entero"), _col("unidades", "Unidades", "entero"),
         _col("ingresos", "Ingresos (Bs)", "moneda"), _col("costo", "Costo (Bs)", "moneda"),
         _col("margen", "Margen bruto (Bs)", "moneda"), _col("margen_pct", "Margen %", "porcentaje")],
        periodo=_texto_periodo(d, h), filtros=_filtros(categoria=categoria, sucursal=sucursal, producto=producto),
        grafico={"etiqueta": "producto", "valor": "margen", "titulo": "Margen bruto por producto (Bs)"},
        avisos=_avisos_cobertura((d, h)),
    )


# ---------------------------------------------------------------------------
# Definición de las herramientas para el modelo (esquemas estrictos)
# ---------------------------------------------------------------------------

_FECHA_DESDE = {"type": "string", "description": "Primer día del período, formato AAAA-MM-DD."}
_FECHA_HASTA = {"type": "string", "description": "Último día del período (incluido), formato AAAA-MM-DD."}
_SUCURSAL = {"type": "string", "enum": [TODAS] + SUCURSALES,
             "description": "Sucursal a consultar; 'todas' para no filtrar."}
_CATEGORIA = {"type": "string", "enum": [TODAS] + CATEGORIAS,
              "description": "Categoría de productos; 'todas' para no filtrar."}
_PRODUCTO = {"type": "string",
             "description": "Código (p. ej. P006) o parte del nombre del producto; cadena vacía para no filtrar."}


def _herramienta(nombre: str, descripcion: str, propiedades: dict) -> dict:
    return {
        "name": nombre, "description": descripcion, "strict": True,
        "input_schema": {"type": "object", "properties": propiedades,
                         "required": list(propiedades), "additionalProperties": False},
    }


HERRAMIENTAS = [
    _herramienta(
        "ventas_por_periodo",
        "Total vendido en bolivianos, unidades, número de tickets y ticket promedio de un período. "
        "Con por_mes=true devuelve además una fila por cada mes del período, el promedio mensual y el mejor mes.",
        {"desde": _FECHA_DESDE, "hasta": _FECHA_HASTA, "sucursal": _SUCURSAL,
         "por_mes": {"type": "boolean", "description": "true para desglosar mes por mes."}}),
    _herramienta(
        "ventas_por_producto",
        "Ranking de productos más vendidos de un período, con unidades, ventas y participación. "
        "Úsala también para saber cuánto se vendió de un producto concreto (parámetro producto).",
        {"desde": _FECHA_DESDE, "hasta": _FECHA_HASTA,
         "top_n": {"type": "integer", "description": "Cuántos productos listar; 0 para listar todos."},
         "categoria": _CATEGORIA, "sucursal": _SUCURSAL, "producto": _PRODUCTO,
         "ordenar_por": {"type": "string", "enum": ["total", "unidades"],
                         "description": "Ordenar por ventas en Bs ('total') o por unidades vendidas."}}),
    _herramienta(
        "ventas_por_sucursal",
        "Ventas, unidades, tickets, ticket promedio y participación de cada sucursal en un período.",
        {"desde": _FECHA_DESDE, "hasta": _FECHA_HASTA}),
    _herramienta(
        "ventas_por_vendedor",
        "Ranking de vendedores de un período, con ventas, unidades, tickets y participación.",
        {"desde": _FECHA_DESDE, "hasta": _FECHA_HASTA, "sucursal": _SUCURSAL}),
    _herramienta(
        "comparar_periodos",
        "Compara dos períodos: ventas, unidades, tickets y ticket promedio de cada uno, y la diferencia y "
        "variación porcentual del período B respecto del período A. Pon en A el período más antiguo.",
        {"desde_a": _FECHA_DESDE, "hasta_a": _FECHA_HASTA, "desde_b": _FECHA_DESDE, "hasta_b": _FECHA_HASTA,
         "sucursal": _SUCURSAL}),
    _herramienta(
        "stock_actual",
        "Existencias actuales por producto y sucursal, con el valor del stock al costo.",
        {"producto": _PRODUCTO, "categoria": _CATEGORIA, "sucursal": _SUCURSAL}),
    _herramienta(
        "productos_bajo_minimo",
        "Productos cuyo stock en alguna sucursal está por debajo del stock mínimo, con las unidades que faltan "
        "y el costo de reponerlas.",
        {"sucursal": _SUCURSAL, "categoria": _CATEGORIA}),
    _herramienta(
        "rotacion_de_inventario",
        "Unidades vendidas en un período frente al stock actual de cada producto: venta diaria promedio, "
        "rotación y días de cobertura (para cuántos días alcanza el stock al ritmo de venta del período).",
        {"desde": _FECHA_DESDE, "hasta": _FECHA_HASTA, "categoria": _CATEGORIA, "sucursal": _SUCURSAL,
         "producto": _PRODUCTO}),
    _herramienta(
        "margen_por_producto",
        "Ingresos, costo, margen bruto en Bs y margen porcentual por producto en un período, con el total general.",
        {"desde": _FECHA_DESDE, "hasta": _FECHA_HASTA, "categoria": _CATEGORIA, "sucursal": _SUCURSAL,
         "producto": _PRODUCTO}),
]

FUNCIONES = {
    "ventas_por_periodo": ventas_por_periodo, "ventas_por_producto": ventas_por_producto,
    "ventas_por_sucursal": ventas_por_sucursal, "ventas_por_vendedor": ventas_por_vendedor,
    "comparar_periodos": comparar_periodos, "stock_actual": stock_actual,
    "productos_bajo_minimo": productos_bajo_minimo, "rotacion_de_inventario": rotacion_de_inventario,
    "margen_por_producto": margen_por_producto,
}


def ejecutar(nombre: str, entrada: dict) -> dict:
    """Ejecuta un reporte por su nombre. Lanza ValueError si el nombre o los parámetros no son válidos."""
    if nombre not in FUNCIONES:
        raise ValueError(f"Herramienta desconocida: {nombre}")
    try:
        return FUNCIONES[nombre](**entrada)
    except TypeError as e:  # parámetros que faltan o sobran
        raise ValueError(f"Parámetros inválidos para {nombre}: {e}") from None


def texto_para_modelo(resultado: dict) -> str:
    """El resultado como texto para el modelo, con las cifras YA formateadas para copiarlas tal cual."""
    tipos = {c["clave"]: c["tipo"] for c in resultado["columnas"]}
    return json.dumps({
        "reporte": resultado["reporte"], "titulo": resultado["titulo"], "periodo": resultado["periodo"],
        "filtros": resultado["filtros"], "avisos": resultado["avisos"],
        "columnas": [c["titulo"] for c in resultado["columnas"]],
        "filas": [[formato_valor(f.get(c), tipos[c]) for c in tipos] for f in resultado["filas"]],
        "totales": {c["titulo"]: formato_valor(resultado["totales"].get(c["clave"]), c["tipo"])
                    for c in resultado["campos_totales"]},
    }, ensure_ascii=False)
