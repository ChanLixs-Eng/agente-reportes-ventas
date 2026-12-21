# Copyright (c) 2026 Juan Luis Barrancos (GitHub: ChanLixs-Eng). Todos los derechos reservados.
# Muestra de portafolio. Prohibido copiar, modificar o reutilizar sin autorización escrita del autor.
# Ver el archivo LICENSE.
"""
Agente de IA para reportes de ventas e inventario (demo de portafolio).

- Responde en lenguaje natural preguntas de negocio: ventas por período, producto,
  sucursal o vendedor, comparaciones, stock, productos bajo mínimo, rotación y margen.
- El modelo nunca hace cuentas: elige un reporte de reportes.py y redacta la
  respuesta; todas las cifras las calcula Python con decimal.Decimal.
- Los datos salen de erp_simulado.py, que hace el papel de la API de un ERP.
- Expone un chat web con tabla, gráfico y descarga CSV en http://localhost:8000
- Anota cada pregunta y el reporte ejecutado en registro_consultas.csv.

Uso:
    python agente.py                      # usa Claude (requiere credenciales, ver README)
    set AGENTE_MODO_SIMULADO=1            # respuestas por reglas, sin llamar a la API

Credenciales: `ant auth login` o la variable de entorno ANTHROPIC_API_KEY.
"""

from __future__ import annotations

import csv
import json
import os
import re
import threading
from datetime import date, datetime, timedelta
from decimal import Decimal
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlparse

import erp_simulado as erp
import reportes
from reportes import (MESES, con_preposicion, etiqueta_periodo, fin_de_mes, formato_bs,
                      formato_numero, formato_valor, normalizar)

# El SDK de Anthropic se importa solo cuando hace falta (modo real), así el modo
# simulado funciona aunque el paquete no esté instalado.

BASE = Path(__file__).resolve().parent
REGISTRO_PATH = BASE / "registro_consultas.csv"

MODEL = "claude-opus-5-5"
MODO_SIMULADO = os.environ.get("AGENTE_MODO_SIMULADO") == "1"
PUERTO = int(os.environ.get("AGENTE_PUERTO", "8000"))

EMPRESA = erp.obtener_empresa()
DATOS_DESDE, DATOS_HASTA = (date.fromisoformat(f) for f in erp.periodo_disponible())
# "Hoy" para la demo es la fecha de corte de los datos, no el reloj del equipo:
# así "este mes" o "último trimestre" significan siempre lo mismo.
FECHA_DE_CORTE = DATOS_HASTA

_lock = threading.Lock()
_sesiones: dict[str, list] = {}
_client = None


# ---------------------------------------------------------------------------
# Prompt del sistema
# ---------------------------------------------------------------------------

def construir_system_prompt() -> str:
    productos = "\n".join(f"- {p['codigo']} · {p['nombre']} · {p['categoria']}" for p in erp.obtener_productos())
    vendedores = "\n".join(f"- {v['nombre']} ({v['sucursal']})" for v in erp.obtener_vendedores())
    return f"""Eres el analista de datos de {EMPRESA['nombre']}, {EMPRESA['rubro']} de {EMPRESA['pais']}. Respondes preguntas de la gerencia sobre ventas e inventario con cifras exactas, usando las herramientas de reportes conectadas al ERP de la empresa.

Regla principal: tú no haces cuentas.
- No sumes, restes, promedies ni calcules porcentajes por tu cuenta, ni siquiera cuentas sencillas. Toda cifra que menciones debe venir escrita en el resultado de una herramienta.
- Copia las cifras tal como vienen en el resultado, con su formato (por ejemplo "Bs 12.345,60" o "8,25 %"). No las redondees ni las conviertas.
- Si la pregunta necesita un número que ninguna herramienta devuelve, dilo con claridad y ofrece el reporte más cercano en lugar de estimarlo.
- Si una herramienta devuelve un error, corrige los parámetros y vuelve a intentarlo, o explica qué dato falta.

Fechas:
- Los datos del ERP van del {DATOS_DESDE.isoformat()} al {DATOS_HASTA.isoformat()}. Para esta demostración, "hoy" es la fecha de corte {FECHA_DE_CORTE.isoformat()}.
- "Este mes", "este trimestre" y "este año" van desde el inicio de ese período hasta la fecha de corte. "Último mes", "último trimestre" y "último año" son el período calendario completo más reciente. "Mes pasado" o "mes anterior" es el mes calendario previo al de la fecha de corte.
- Si no se indica el año de un mes, usa el más reciente que tenga datos. Si la pregunta no indica período, usa el año de la fecha de corte y dilo en la respuesta.
- Las herramientas reciben fechas en formato AAAA-MM-DD, con el último día incluido.

Cómo responder:
- La interfaz ya le muestra al usuario la tabla completa y un gráfico de cada reporte que pidas, así que no repitas la tabla. Responde en 2 a 4 frases con el dato principal y lo más destacado.
- Texto plano, sin Markdown ni tablas. Español de Bolivia, tono profesional y directo. Importes en bolivianos (Bs).
- Di siempre a qué período y a qué filtros (sucursal, categoría, producto) corresponde la cifra.
- Si el resultado trae avisos (por ejemplo, un período sin datos), menciónalos.
- Solo atiendes consultas de ventas e inventario de la empresa. Si te piden otra cosa, dilo con amabilidad y sugiere una consulta que sí puedas resolver.

DATOS DE REFERENCIA
Sucursales: {', '.join(reportes.SUCURSALES)}
Categorías: {', '.join(reportes.CATEGORIAS)}
Vendedores:
{vendedores}
Productos (código · nombre · categoría):
{productos}
"""


SYSTEM_PROMPT = construir_system_prompt()
TOOLS = reportes.HERRAMIENTAS


# ---------------------------------------------------------------------------
# Herramientas (las mismas funciones para Claude y para el modo simulado)
# ---------------------------------------------------------------------------

def ejecutar_herramienta(nombre: str, entrada: dict) -> tuple[str, dict, bool]:
    """Devuelve (texto para el modelo, evento para la interfaz, hubo_error)."""
    try:
        resultado = reportes.ejecutar(nombre, entrada)
    except ValueError as e:
        return f"Error: {e}", {"tipo": "error", "herramienta": nombre, "entrada": entrada, "detalle": str(e)}, True
    evento = {"tipo": "reporte", "herramienta": nombre, "entrada": entrada, "resultado": resultado}
    return reportes.texto_para_modelo(resultado), evento, False


# ---------------------------------------------------------------------------
# Cerebro: Claude
# ---------------------------------------------------------------------------

def _get_client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic()
    return _client


def _texto_de(response) -> str:
    return "".join(b.text for b in response.content if b.type == "text").strip()


def responder_con_claude(mensajes: list) -> tuple[str, list[dict], bool]:
    """Devuelve (texto, eventos, turno_completo). Agrega a `mensajes` lo que se va conversando."""
    client = _get_client()
    eventos: list[dict] = []

    for _ in range(6):  # tope de vueltas de herramientas por mensaje
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=4096,
            system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
            messages=mensajes,
            tools=TOOLS,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

        mensajes.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "refusal":
            return (
                "Esa consulta no la puedo atender. ¿Te ayudo con un reporte de ventas o de inventario?",
                eventos, False,
            )

        if response.stop_reason == "max_tokens":
            return _texto_de(response) or "Se me cortó la respuesta, ¿me repites la consulta?", eventos, False

        usos = [b for b in response.content if b.type == "tool_use"]
        if not usos:
            return _texto_de(response), eventos, True

        resultados = []
        for uso in usos:
            texto, evento, hubo_error = ejecutar_herramienta(uso.name, dict(uso.input))
            eventos.append(evento)
            resultado = {"type": "tool_result", "tool_use_id": uso.id, "content": texto}
            if hubo_error:
                resultado["is_error"] = True
            resultados.append(resultado)
        mensajes.append({"role": "user", "content": resultados})

    return "La consulta necesitó demasiados pasos. Intenta con una pregunta más concreta.", eventos, False


# ---------------------------------------------------------------------------
# Interpretación de períodos en español (función pura, con pruebas)
# ---------------------------------------------------------------------------

class Periodo(NamedTuple):
    desde: date
    hasta: date

    @property
    def etiqueta(self) -> str:
        return etiqueta_periodo(self.desde, self.hasta)


_MES = "(" + "|".join(MESES + ["setiembre"]) + ")"
_ANIO = r"(?:\s+(?:de\s+|del\s+)?(20\d{2})\b)?"
_NUMEROS = {"un": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
            "ocho": 8, "nueve": 9, "diez": 10, "doce": 12, "quince": 15, "veinte": 20}
_NUM = r"(\d{1,3}|" + "|".join(_NUMEROS) + ")"
_ORDINALES = {"primer": 1, "primero": 1, "1er": 1, "segundo": 2, "2do": 2, "tercer": 3, "tercero": 3,
              "3er": 3, "cuarto": 4, "4to": 4}
_FECHA = (r"(?<!top )\b(?:(\d{4})-(\d{1,2})-(\d{1,2})|(\d{1,2})/(\d{1,2})/(\d{4})|"
          r"(\d{1,2})\s+de\s+" + _MES + _ANIO + r")")


def _numero(texto: str) -> int:
    return int(texto) if texto.isdigit() else _NUMEROS[texto]


def _n_mes(nombre: str) -> int:
    return 9 if nombre == "setiembre" else MESES.index(nombre) + 1


def _sumar_meses(anio: int, mes: int, n: int) -> tuple[int, int]:
    indice = anio * 12 + (mes - 1) + n
    return indice // 12, indice % 12 + 1


def _anio_del_mes(mes: int, anio: str | None, hoy: date) -> int:
    """Sin año explícito, el mes más reciente que no sea posterior a `hoy`."""
    if anio:
        return int(anio)
    return hoy.year if mes <= hoy.month else hoy.year - 1


def _meses(anio: int, mes: int, cuantos: int = 1) -> Periodo:
    """Período de `cuantos` meses calendario completos que empieza en (anio, mes)."""
    anio_fin, mes_fin = _sumar_meses(anio, mes, cuantos - 1)
    return Periodo(date(anio, mes, 1), fin_de_mes(anio_fin, mes_fin))


def _ultimo_bloque_completo(hoy: date, meses_por_bloque: int) -> Periodo:
    """Último mes (1), trimestre (3), semestre (6) o año (12) calendario ya completo en la fecha `hoy`."""
    inicio = ((hoy.month - 1) // meses_por_bloque) * meses_por_bloque + 1
    actual = _meses(hoy.year, inicio, meses_por_bloque)
    if hoy >= actual.hasta:
        return actual
    return _meses(*_sumar_meses(hoy.year, inicio, -meses_por_bloque), meses_por_bloque)


def _bloque_anterior(hoy: date, meses_por_bloque: int) -> Periodo:
    inicio = ((hoy.month - 1) // meses_por_bloque) * meses_por_bloque + 1
    return _meses(*_sumar_meses(hoy.year, inicio, -meses_por_bloque), meses_por_bloque)


def _bloque_en_curso(hoy: date, meses_por_bloque: int) -> Periodo:
    inicio = ((hoy.month - 1) // meses_por_bloque) * meses_por_bloque + 1
    return Periodo(date(hoy.year, inicio, 1), hoy)


_BLOQUES = {"mes": 1, "trimestre": 3, "semestre": 6, "ano": 12}


def interpretar_periodos(texto: str, hoy: date) -> list[Periodo]:
    """Todos los períodos que menciona un texto en español, en el orden en que aparecen.

    Función pura: no lee datos ni el reloj; `hoy` es la fecha de referencia.
    Reglas principales:
      - "noviembre", "marzo de 2026": el mes calendario (sin año, el más reciente).
      - "de enero a marzo", "entre abril y junio": del primer día del primero al último del segundo.
      - "del 1 al 15 de marzo", "del 2026-03-01 al 2026-03-15", "01/03/2026 al 15/03/2026": rango exacto.
      - "primer trimestre", "segundo semestre", "2026": el bloque calendario completo.
      - "este mes / trimestre / semestre / año": desde su inicio hasta `hoy`.
      - "último mes / trimestre / semestre / año": el bloque calendario completo más reciente.
      - "mes / trimestre / semestre / año pasado (o anterior)": el bloque previo al que contiene a `hoy`.
      - "últimos N meses": N meses completos; "últimos N días" y "últimas N semanas": terminan en `hoy`.
    """
    t = normalizar(texto)
    hallados: list[tuple[int, Periodo]] = []

    def borrar(inicio: int, fin: int) -> None:
        nonlocal t
        t = t[:inicio] + " " * (fin - inicio) + t[fin:]

    def consumir(patron: str, construir) -> None:
        while True:
            m = re.search(patron, t)
            if not m:
                return
            try:
                periodo = construir(m)
            except ValueError:  # fecha imposible, p. ej. 31 de febrero
                periodo = None
            if periodo and periodo.desde <= periodo.hasta:
                hallados.append((m.start(), periodo))
            borrar(m.start(), m.end())

    # 1. "del 1 al 15 de marzo [de 2026]"
    def dias_del_mes(m) -> Periodo:
        mes = _n_mes(m.group(3))
        anio = _anio_del_mes(mes, m.group(4), hoy)
        return Periodo(date(anio, mes, int(m.group(1))), date(anio, mes, int(m.group(2))))

    consumir(r"\b(\d{1,2})\s+(?:al|a|hasta\s+el|hasta|y\s+el|y)\s+(\d{1,2})\s+de\s+" + _MES + _ANIO, dias_del_mes)

    # 2. Fechas completas: solas (un día) o de a pares unidas por "al", "hasta", "y" (un rango)
    def a_fecha(m) -> date | None:
        try:
            if m.group(1):
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if m.group(4):
                return date(int(m.group(6)), int(m.group(5)), int(m.group(4)))
            mes = _n_mes(m.group(8))
            return date(_anio_del_mes(mes, m.group(9), hoy), mes, int(m.group(7)))
        except ValueError:
            return None

    fechas = [(m.start(), m.end(), a_fecha(m)) for m in re.finditer(_FECHA, t)]
    i = 0
    while i < len(fechas):
        inicio, fin, fecha = fechas[i]
        siguiente = fechas[i + 1] if i + 1 < len(fechas) else None
        if (fecha and siguiente and siguiente[2] and fecha <= siguiente[2]
                and re.fullmatch(r"\s*(?:al|a|hasta(?:\s+el)?|y(?:\s+el)?|-)\s*", t[fin:siguiente[0]])):
            hallados.append((inicio, Periodo(fecha, siguiente[2])))
            i += 2
        else:
            if fecha:
                hallados.append((inicio, Periodo(fecha, fecha)))
            i += 1
    for inicio, fin, _ in fechas:
        borrar(inicio, fin)

    # 3. "de enero a marzo", "desde abril hasta junio de 2026", "entre octubre y diciembre"
    def rango_de_meses(m) -> Periodo:
        mes1, mes2 = _n_mes(m.group(1)), _n_mes(m.group(3))
        if m.group(4):
            anio2 = int(m.group(4))
            anio1 = int(m.group(2)) if m.group(2) else (anio2 if mes1 <= mes2 else anio2 - 1)
        elif m.group(2):
            anio1 = int(m.group(2))
            anio2 = anio1 if mes1 <= mes2 else anio1 + 1
        else:
            anio2 = _anio_del_mes(mes2, None, hoy)
            anio1 = anio2 if mes1 <= mes2 else anio2 - 1
        return Periodo(date(anio1, mes1, 1), fin_de_mes(anio2, mes2))

    consumir(r"(?:\b(?:de|desde)\s+)?\b" + _MES + _ANIO + r"\s+(?:al|a|hasta)\s+" + _MES + _ANIO, rango_de_meses)
    consumir(r"\bentre\s+" + _MES + _ANIO + r"\s+y\s+" + _MES + _ANIO, rango_de_meses)

    # 4. "primer trimestre [de 2026]", "segundo semestre"
    def bloque_ordinal(m) -> Periodo | None:
        n, tamano = _ORDINALES[m.group(1)], _BLOQUES[m.group(2)]
        if n > 12 // tamano:
            return None
        return _meses(int(m.group(3)) if m.group(3) else hoy.year, (n - 1) * tamano + 1, tamano)

    consumir(r"\b(" + "|".join(_ORDINALES) + r")\s+(trimestre|semestre)\b" + _ANIO, bloque_ordinal)

    # 5. Períodos relativos a `hoy`
    def ultimos_n(m) -> Periodo:
        n, unidad = _numero(m.group(1)), m.group(2)
        if unidad == "meses":
            fin = _ultimo_bloque_completo(hoy, 1)
            return Periodo(date(*_sumar_meses(fin.desde.year, fin.desde.month, -(n - 1)), 1), fin.hasta)
        return Periodo(hoy - timedelta(days=n * (7 if unidad == "semanas" else 1) - 1), hoy)

    consumir(r"\bultim[oa]s\s+" + _NUM + r"\s+(dias|semanas|meses)\b", ultimos_n)
    consumir(r"\bultimo\s+(mes|trimestre|semestre|ano)\b",
             lambda m: _ultimo_bloque_completo(hoy, _BLOQUES[m.group(1)]))
    consumir(r"\b(mes|trimestre|semestre|ano)\s+(?:pasado|anterior)\b",
             lambda m: _bloque_anterior(hoy, _BLOQUES[m.group(1)]))
    consumir(r"\beste\s+(mes|trimestre|semestre|ano)\b|\b(mes|trimestre|semestre|ano)\s+(?:actual|en\s+curso)\b",
             lambda m: _bloque_en_curso(hoy, _BLOQUES[m.group(1) or m.group(2)]))
    consumir(r"\ben\s+lo\s+que\s+va\s+del\s+(mes|trimestre|semestre|ano)\b",
             lambda m: _bloque_en_curso(hoy, _BLOQUES[m.group(1)]))
    consumir(r"\bultima\s+semana\b", lambda m: Periodo(hoy - timedelta(days=6), hoy))
    consumir(r"\bsemana\s+(?:pasada|anterior)\b",
             lambda m: Periodo(hoy - timedelta(days=hoy.weekday() + 7), hoy - timedelta(days=hoy.weekday() + 1)))
    consumir(r"\besta\s+semana\b", lambda m: Periodo(hoy - timedelta(days=hoy.weekday()), hoy))
    consumir(r"\bhoy\b", lambda m: Periodo(hoy, hoy))
    consumir(r"\bayer\b", lambda m: Periodo(hoy - timedelta(days=1), hoy - timedelta(days=1)))

    # 6. Meses sueltos: "noviembre", "marzo de 2026"
    def mes_suelto(m) -> Periodo:
        mes = _n_mes(m.group(1))
        return _meses(_anio_del_mes(mes, m.group(2), hoy), mes)

    consumir(r"\b" + _MES + r"\b" + _ANIO, mes_suelto)

    # 7. Años sueltos: "2026"
    consumir(r"\b(20\d{2})\b", lambda m: _meses(int(m.group(1)), 1, 12))

    return [periodo for _, periodo in sorted(hallados, key=lambda h: h[0])]


def interpretar_periodo(texto: str, hoy: date) -> Periodo | None:
    """El primer período que menciona el texto, o None si no menciona ninguno."""
    periodos = interpretar_periodos(texto, hoy)
    return periodos[0] if periodos else None


def periodo_previo(p: Periodo) -> Periodo:
    """El período inmediatamente anterior y del mismo tamaño (para "frente al período anterior")."""
    if p.desde.day == 1 and p.hasta == fin_de_mes(p.hasta.year, p.hasta.month):
        cuantos = (p.hasta.year - p.desde.year) * 12 + p.hasta.month - p.desde.month + 1
        return _meses(*_sumar_meses(p.desde.year, p.desde.month, -cuantos), cuantos)
    dias = (p.hasta - p.desde).days + 1
    return Periodo(p.desde - timedelta(days=dias), p.desde - timedelta(days=1))


# ---------------------------------------------------------------------------
# Cerebro de prueba (sin API): reglas que eligen la herramienta y sus parámetros
# ---------------------------------------------------------------------------

_ALIAS_SUCURSAL = {"cbba": "Cochabamba", "cocha": "Cochabamba", "lpz": "La Paz", "scz": "Santa Cruz"}
_ALIAS_CATEGORIA = {"higiene": "Cuidado personal", "aseo personal": "Cuidado personal", "bebida": "Bebidas",
                    "abarrote": "Abarrotes", "snack": "Snacks", "golosinas": "Snacks"}
_PALABRAS_PRODUCTO = sorted({
    re.sub(r"s$", "", normalizar(p["nombre"]).split()[0])
    for p in erp.obtener_productos() if len(normalizar(p["nombre"]).split()[0]) >= 4
})


def _detectar_sucursal(t: str) -> str:
    for sucursal in reportes.SUCURSALES:
        if re.search(r"\b" + re.escape(normalizar(sucursal)) + r"\b", t):
            return sucursal
    for alias, sucursal in _ALIAS_SUCURSAL.items():
        if re.search(r"\b" + alias + r"\b", t):
            return sucursal
    return reportes.TODAS


def _detectar_categoria(t: str) -> str:
    for categoria in reportes.CATEGORIAS:
        if re.search(r"\b" + re.escape(normalizar(categoria)) + r"\b", t):
            return categoria
    for alias, categoria in _ALIAS_CATEGORIA.items():
        if re.search(r"\b" + alias + r"\b", t):
            return categoria
    return reportes.TODAS


def _detectar_producto(t: str) -> str:
    m = re.search(r"\bp\d{3}\b", t)
    if m:
        return m.group(0).upper()
    for palabra in _PALABRAS_PRODUCTO:
        if re.search(r"\b" + palabra + r"(?:s|es)?\b", t):
            return palabra
    return ""


def _extraer_top(t: str) -> tuple[int | None, str]:
    """Busca "top 5", "los 3 productos más vendidos"... Devuelve (N, texto sin esa parte)."""
    patrones = [
        r"\btop\s*(\d{1,2})\b",
        r"\b" + _NUM + r"\s+(?:mejores\s+|principales\s+|primeros\s+)?(?:productos|articulos|vendedores)\b",
        r"\b(?:los|las)\s+" + _NUM + r"\s+(?:mas|mejores|principales|primeros)\b",
    ]
    for patron in patrones:
        m = re.search(patron, t)
        if m:
            return _numero(m.group(1)), t[:m.start(1)] + " " * len(m.group(1)) + t[m.end(1):]
    return None, t


def interpretar_pregunta(texto: str, hoy: date) -> tuple[str, dict, list[str]] | None:
    """Convierte una pregunta en (herramienta, parámetros, notas). None si no la entiende.

    Función pura: solo decide QUÉ reporte pedir; no calcula ninguna cifra.
    """
    t = re.sub(r"[¿?¡!.,;:()\"']", " ", normalizar(texto))
    t = re.sub(r"\s+", " ", t).strip()

    def hay(patron: str) -> bool:
        return re.search(patron, t) is not None

    comparar = hay(r"\bcompar|\bversus\b|\bvs\b|\bfrente al?\b|\brespecto (?:al?|del?)\b|\bcontra\b|\bcreci|"
                   r"\bvariacion|\bsubieron\b|\bbajaron\b|\bcayeron\b|\baument|\bdisminuy")
    top_n, sin_top = _extraer_top(t)
    # En una comparación, "entre octubre y noviembre" son dos períodos, no un rango.
    periodos = interpretar_periodos(re.sub(r"\bentre\b", " ", sin_top) if comparar else sin_top, hoy)
    sucursal, categoria, producto = _detectar_sucursal(t), _detectar_categoria(t), _detectar_producto(t)
    notas: list[str] = []

    def periodo(por_defecto: Periodo | None = None) -> Periodo:
        if not periodos:
            p = por_defecto or Periodo(date(hoy.year, 1, 1), hoy)
            notas.append(f"Como no indicaste un período, usé {p.etiqueta}.")
            return p
        p = periodos[0]
        for otro in sorted(periodos[1:]):  # "octubre y noviembre" -> un solo período si son contiguos
            if otro.desde == p.hasta + timedelta(days=1):
                p = Periodo(p.desde, otro.hasta)
            elif p.desde == otro.hasta + timedelta(days=1):
                p = Periodo(otro.desde, p.hasta)
            else:
                notas.append(f"Mencionaste varios períodos; tomé {p.etiqueta}.")
                break
        return p

    def fechas(p: Periodo) -> dict:
        return {"desde": p.desde.isoformat(), "hasta": p.hasta.isoformat()}

    def avisar_filtros_no_aplicados(**detectados: str) -> None:
        """Deja constancia de los filtros que la pregunta menciona pero el reporte elegido no admite."""
        for nombre, valor in detectados.items():
            if valor not in ("", reportes.TODAS):
                notas.append(f"Este reporte no filtra por {nombre}: incluye todo, no solo «{valor}».")

    if hay(r"\bminimo|\breponer|\breposicion|\breabastec|\bquiebre|\bsin stock\b|\bpor agotarse\b|\bagotad"):
        avisar_filtros_no_aplicados(producto=producto)
        return "productos_bajo_minimo", {"sucursal": sucursal, "categoria": categoria}, notas

    if hay(r"\brotacion|\bcobertura|\bdias de (?:stock|inventario)\b|\bcuanto dura|\balcanza"):
        p = periodo(_ultimo_bloque_completo(hoy, 3))
        return "rotacion_de_inventario", {**fechas(p), "categoria": categoria, "sucursal": sucursal,
                                          "producto": producto}, notas

    if hay(r"\bmargen|\brentab|\bganancia|\butilidad|\bganamos\b"):
        p = periodo()
        return "margen_por_producto", {**fechas(p), "categoria": categoria, "sucursal": sucursal,
                                       "producto": producto}, notas

    if comparar:
        if len(periodos) >= 2:
            a, b = sorted(periodos[:2])
        elif len(periodos) == 1:
            a, b = periodo_previo(periodos[0]), periodos[0]
            notas.append(f"Comparé {b.etiqueta} con el período anterior del mismo tamaño ({a.etiqueta}).")
        else:
            b = _ultimo_bloque_completo(hoy, 1)
            a = periodo_previo(b)
            notas.append(f"Como no indicaste períodos, comparé {b.etiqueta} con {a.etiqueta}.")
        return "comparar_periodos", {"desde_a": a.desde.isoformat(), "hasta_a": a.hasta.isoformat(),
                                     "desde_b": b.desde.isoformat(), "hasta_b": b.hasta.isoformat(),
                                     "sucursal": sucursal}, notas

    if hay(r"\bstock\b|\binventario|\bexistencia|\balmacen|\bquedan?\b|\bdisponib|\bunidades (?:hay|tenemos)\b"):
        return "stock_actual", {"producto": producto, "categoria": categoria, "sucursal": sucursal}, notas

    if hay(r"\bvendedor|\bquien vendio\b|\bequipo de ventas\b|\bequipo comercial\b"):
        avisar_filtros_no_aplicados(producto=producto, categoría=categoria)
        return "ventas_por_vendedor", {**fechas(periodo()), "sucursal": sucursal}, notas

    por_sucursal = hay(r"\bsucursal|\bciudad|\bregional") and (
        sucursal == reportes.TODAS or hay(r"\bpor sucursal\b|\bsucursales\b|\bcada sucursal\b|\bpor ciudad\b"))
    de_productos = hay(r"\bproductos?\b|\barticulos?\b|\btop\b|\bmas vendid|\branking\b") or bool(producto)
    if por_sucursal and not de_productos and categoria == reportes.TODAS:
        return "ventas_por_sucursal", fechas(periodo()), notas

    # Las ventas de un producto o de una categoría se ven en el ranking de productos.
    if de_productos or categoria != reportes.TODAS:
        if por_sucursal:
            notas.append("El reporte por producto no se desglosa por sucursal; muestra el total de las sucursales.")
        todos = bool(producto) or not de_productos
        return "ventas_por_producto", {
            **fechas(periodo()), "top_n": 0 if todos else (top_n or 10), "categoria": categoria,
            "sucursal": sucursal, "producto": producto,
            "ordenar_por": "unidades" if hay(r"\bunidades\b|\bcantidad") else "total",
        }, notas

    if hay(r"\bvend|\bventa|\bfactur|\bingreso|\bticket|\bcomo (?:nos )?fue\b|\bresumen\b") or periodos \
            or sucursal != reportes.TODAS:
        por_mes = hay(r"\bpor mes\b|\bmensual|\bmes a mes\b|\bcada mes\b|\bevolucion|\btendencia")
        return "ventas_por_periodo", {**fechas(periodo()), "sucursal": sucursal, "por_mes": por_mes}, notas

    return None


AYUDA = (
    "Puedo responder con cifras exactas sobre ventas e inventario. Prueba con:\n"
    "• ¿Cuánto vendimos en noviembre por sucursal?\n"
    "• Top 5 productos del último trimestre\n"
    "• Compara octubre con noviembre\n"
    "• ¿Qué productos están por debajo del stock mínimo?\n"
    "• ¿Quién fue el mejor vendedor de 2026?\n"
    "• Margen de los productos de la categoría Bebidas\n"
    "• Rotación de inventario de Abarrotes"
)


def _texto_filtros(filtros: dict) -> str:
    partes = []
    if filtros.get("producto"):
        partes.append(f"producto «{filtros['producto']}»")
    if filtros.get("categoria"):
        partes.append(f"categoría {filtros['categoria']}")
    if filtros.get("sucursal"):
        partes.append(f"sucursal {filtros['sucursal']}")
    return f" ({', '.join(partes)})" if partes else ""


def redactar_respuesta(resultado: dict, notas: list[str]) -> str:
    """Redacta la respuesta del modo simulado. Solo copia cifras del resultado; no calcula nada."""
    r, tot, filas = resultado, resultado["totales"], resultado["filas"]
    filtros = _texto_filtros(r["filtros"])
    reporte = r["reporte"]
    entero = lambda n: formato_numero(n, 0)  # noqa: E731
    pct = lambda v: formato_valor(v, "porcentaje")  # noqa: E731
    en_periodo = con_preposicion(r["periodo"]["etiqueta"]) if r["periodo"] and "etiqueta" in r["periodo"] else ""

    if reporte == "ventas_por_periodo":
        if tot["tickets"] == 0:
            texto = f"No hay ventas registradas {en_periodo}{filtros}."
        else:
            texto = (f"Las ventas {en_periodo}{filtros} suman {formato_bs(tot['total'])}: "
                     f"{entero(tot['unidades'])} unidades en {entero(tot['tickets'])} tickets, "
                     f"con un ticket promedio de {formato_bs(tot['ticket_promedio'])}.")
            if "mejor_mes" in tot:
                texto += (f" El mejor mes fue {tot['mejor_mes']} con {formato_bs(tot['ventas_mejor_mes'])} "
                          f"y el promedio mensual es {formato_bs(tot['promedio_mensual'])}.")

    elif reporte == "ventas_por_producto":
        if not filas:
            texto = f"No hay ventas registradas {en_periodo}{filtros}."
        elif tot["productos_con_ventas"] == 1:
            unico = filas[0]
            texto = (f"Ventas de {unico['producto']} {en_periodo}{filtros}: {formato_bs(unico['total'])} "
                     f"en {entero(unico['unidades'])} unidades.")
        else:
            primero = filas[0]
            medida = (f"{entero(primero['unidades'])} unidades" if r["grafico"]["valor"] == "unidades"
                      else formato_bs(primero["total"]))
            texto = (f"El producto más vendido {en_periodo}{filtros} fue {primero['producto']} con {medida} "
                     f"({pct(primero['participacion_pct'])} de las ventas).")
            if tot["productos_listados"] < tot["productos_con_ventas"]:
                texto += (f" Los {tot['productos_listados']} productos listados suman {formato_bs(tot['total_listado'])}, "
                          f"el {pct(tot['participacion_listado_pct'])} de los {formato_bs(tot['total'])} vendidos.")
            else:
                texto += (f" En total: {formato_bs(tot['total'])} y {entero(tot['unidades'])} unidades "
                          f"en {tot['productos_con_ventas']} productos.")

    elif reporte == "ventas_por_sucursal":
        if tot["tickets"] == 0:
            texto = f"No hay ventas registradas {en_periodo}."
        else:
            primera = filas[0]
            resto = "; ".join(f"{f['sucursal']}: {formato_bs(f['total'])} ({pct(f['participacion_pct'])})"
                              for f in filas[1:])
            texto = (f"Las ventas {en_periodo} suman {formato_bs(tot['total'])} en {entero(tot['tickets'])} tickets. "
                     f"La sucursal con más ventas fue {primera['sucursal']} con {formato_bs(primera['total'])} "
                     f"({pct(primera['participacion_pct'])} del total). Le siguen {resto}.")

    elif reporte == "ventas_por_vendedor":
        if tot["tickets"] == 0:
            texto = f"No hay ventas registradas {en_periodo}{filtros}."
        else:
            primero = filas[0]
            texto = (f"En el ranking de vendedores {en_periodo}{filtros}, el primer lugar es "
                     f"{primero['vendedor']} ({primero['sucursal']}) con "
                     f"{formato_bs(primero['total'])} en {entero(primero['tickets'])} tickets, el "
                     f"{pct(primero['participacion_pct'])} de las ventas.")
            if len(filas) > 1:
                texto += f" En segundo lugar quedó {filas[1]['vendedor']} con {formato_bs(filas[1]['total'])}."

    elif reporte == "comparar_periodos":
        a, b = filas
        nombre_a, nombre_b = r["periodo"]["a"]["etiqueta"], r["periodo"]["b"]["etiqueta"]
        diferencia = Decimal(tot["diferencia_total"])
        if diferencia == 0:
            cambio = "se mantuvieron sin cambio"
        else:
            sentido = "subieron" if diferencia > 0 else "bajaron"
            cambio = f"{sentido} {formato_bs(abs(diferencia))}"
            if tot["variacion_total_pct"] is not None:
                cambio += f" ({pct(tot['variacion_total_pct'])})"
        texto = (f"Ventas{filtros}: {formato_bs(a['total'])} en {nombre_a} y {formato_bs(b['total'])} en {nombre_b}. "
                 f"De un período al otro {cambio}. Tickets: {entero(a['tickets'])} y {entero(b['tickets'])}; "
                 f"unidades: {entero(a['unidades'])} y {entero(b['unidades'])}.")

    elif reporte == "stock_actual":
        if not filas:
            texto = f"No encontré productos con ese filtro{filtros}."
        elif len(filas) == 1:
            f = filas[0]
            detalle = ", ".join(f"{s}: {entero(f[s])}" for s in reportes.SUCURSALES if s in f)
            texto = (f"Hay {entero(f['stock'])} unidades de {f['producto']}{filtros}"
                     + (f" ({detalle})" if detalle else "")
                     + f". El mínimo por sucursal es {entero(f['minimo_por_sucursal'])} y el stock vale "
                       f"{formato_bs(f['valor_costo'])} al costo.")
        else:
            texto = (f"Stock actual{filtros}: {entero(tot['unidades'])} unidades en {tot['productos']} productos, "
                     f"valorizadas en {formato_bs(tot['valor_costo'])} al costo.")

    elif reporte == "productos_bajo_minimo":
        if not filas:
            texto = f"Ningún producto está por debajo del stock mínimo{filtros}."
        else:
            f = filas[0]
            texto = (f"Hay {tot['casos']} casos por debajo del stock mínimo{filtros}, en {tot['productos_distintos']} "
                     f"productos distintos. Faltan {entero(tot['unidades_faltantes'])} unidades para llegar al mínimo, "
                     f"que cuestan {formato_bs(tot['costo_reposicion'])} al costo. El más urgente es {f['producto']} en "
                     f"{f['sucursal']}: tiene {entero(f['stock'])} y el mínimo es {entero(f['stock_minimo'])}.")

    elif reporte == "rotacion_de_inventario":
        if not filas:
            texto = f"No encontré productos con ese filtro{filtros}."
        else:
            texto = (f"Rotación {en_periodo}{filtros}, sobre {tot['dias_periodo']} días: se vendieron "
                     f"{entero(tot['unidades_vendidas'])} unidades y hay {entero(tot['stock'])} en stock")
            if tot["dias_cobertura"] is None:
                texto += ". No hubo ventas en el período, así que no se puede estimar la cobertura."
            else:
                f = filas[0]
                texto += (f", lo que alcanza para {formato_valor(tot['dias_cobertura'], 'decimal')} días al ritmo de "
                          f"venta del período. El que se agota antes es {f['producto']}: "
                          f"{formato_valor(f['dias_cobertura'], 'decimal')} días de cobertura.")

    elif reporte == "margen_por_producto":
        if not filas:
            texto = f"No hay ventas registradas {en_periodo}{filtros}."
        else:
            f = filas[0]
            texto = (f"Margen {en_periodo}{filtros}: ingresos de {formato_bs(tot['ingresos'])}, costo de "
                     f"{formato_bs(tot['costo'])} y margen bruto de {formato_bs(tot['margen'])} "
                     f"({pct(tot['margen_pct'])}). El producto que más margen aportó fue {f['producto']} con "
                     f"{formato_bs(f['margen'])} ({pct(f['margen_pct'])}).")
    else:
        texto = r["titulo"]

    return " ".join([texto] + r["avisos"] + notas)


def responder_simulado(mensaje: str) -> tuple[str, list[dict]]:
    plan = interpretar_pregunta(mensaje, FECHA_DE_CORTE)
    if plan is None:
        return AYUDA, []
    nombre, entrada, notas = plan
    _, evento, hubo_error = ejecutar_herramienta(nombre, entrada)  # la misma función que usa Claude
    if hubo_error:
        return f"No pude generar el reporte: {evento['detalle']}", [evento]
    return redactar_respuesta(evento["resultado"], notas), [evento]


# ---------------------------------------------------------------------------
# Lógica de conversación
# ---------------------------------------------------------------------------

def registrar_consulta(sesion: str, pregunta: str, eventos: list[dict]) -> None:
    """Deja constancia de cada pregunta y del reporte que se ejecutó para responderla (auditoría)."""
    filas = [[e["herramienta"], json.dumps(e["entrada"], ensure_ascii=False)] for e in eventos] or [["", ""]]
    ahora = datetime.now().isoformat(timespec="seconds")
    modo = "simulado" if MODO_SIMULADO else MODEL
    with _lock:
        nuevo = not REGISTRO_PATH.exists()
        with open(REGISTRO_PATH, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if nuevo:
                w.writerow(["fecha", "sesion", "modo", "pregunta", "herramienta", "parametros"])
            for herramienta, parametros in filas:
                w.writerow([ahora, sesion, modo, pregunta, herramienta, parametros])


def responder(sesion: str, mensaje: str) -> dict:
    if MODO_SIMULADO:
        texto, eventos = responder_simulado(mensaje)
        registrar_consulta(sesion, mensaje, eventos)
        return {"ok": True, "respuesta": texto, "eventos": eventos}

    import anthropic

    with _lock:
        historial = list(_sesiones.get(sesion, []))
    historial.append({"role": "user", "content": mensaje})

    try:
        texto, eventos, completo = responder_con_claude(historial)
        if completo:  # solo se guarda el turno si terminó bien; así el historial siempre es válido
            with _lock:
                _sesiones[sesion] = historial
        registrar_consulta(sesion, mensaje, eventos)
        return {"ok": True, "respuesta": texto, "eventos": eventos}
    except (anthropic.AuthenticationError, TypeError):
        # TypeError: el SDK no encontró ninguna credencial (ni API key ni sesión de `ant auth login`)
        return {"ok": False, "error": "Faltan credenciales de Anthropic. Ejecuta `ant auth login` o define ANTHROPIC_API_KEY y reinicia el agente."}
    except anthropic.RateLimitError:
        return {"ok": False, "error": "Demasiadas consultas seguidas. Intenta en unos segundos."}
    except anthropic.APIStatusError as e:
        return {"ok": False, "error": f"Error de la API ({e.status_code}): {e.message}"}
    except anthropic.APIConnectionError:
        return {"ok": False, "error": "Sin conexión con la API. Revisa tu internet."}


def reiniciar(sesion: str) -> None:
    with _lock:
        _sesiones.pop(sesion, None)


def estado() -> dict:
    ventas = erp.obtener_ventas(DATOS_DESDE.isoformat(), DATOS_HASTA.isoformat())
    return {
        "empresa": EMPRESA["nombre"],
        "aviso": EMPRESA["aviso"],
        "modo": "simulado" if MODO_SIMULADO else MODEL,
        "datos": {
            "desde": DATOS_DESDE.isoformat(), "hasta": DATOS_HASTA.isoformat(),
            "etiqueta": etiqueta_periodo(DATOS_DESDE, DATOS_HASTA),
            "lineas_de_venta": len(ventas), "tickets": len({v["ticket"] for v in ventas}),
            "productos": len(erp.obtener_productos()), "sucursales": reportes.SUCURSALES,
            "categorias": reportes.CATEGORIAS,
        },
    }


# ---------------------------------------------------------------------------
# Servidor web
# ---------------------------------------------------------------------------

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE / "web"), **kwargs)

    def log_message(self, fmt, *args):  # solo registra llamadas a la API
        if args and "/api/" in str(args[0]):
            super().log_message(fmt, *args)

    def _json(self, codigo: int, datos: dict | list) -> None:
        cuerpo = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        ruta = urlparse(self.path).path
        if ruta == "/api/estado":
            return self._json(200, estado())
        if ruta == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        ruta = urlparse(self.path).path
        largo = int(self.headers.get("Content-Length", 0))
        try:
            datos = json.loads(self.rfile.read(largo) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "error": "JSON inválido"})
        if not isinstance(datos, dict):
            return self._json(400, {"ok": False, "error": "JSON inválido"})

        sesion = str(datos.get("sesion") or "web")[:64]
        if ruta == "/api/chat":
            mensaje = str(datos.get("mensaje", "")).strip()[:2000]
            if not mensaje:
                return self._json(400, {"ok": False, "error": "Mensaje vacío"})
            return self._json(200, responder(sesion, mensaje))
        if ruta == "/api/reiniciar":
            reiniciar(sesion)
            return self._json(200, {"ok": True})
        return self._json(404, {"ok": False, "error": "Ruta no encontrada"})


def main() -> None:
    servidor = ThreadingHTTPServer(("127.0.0.1", PUERTO), Handler)
    modo = "SIMULADO (sin API)" if MODO_SIMULADO else f"Claude ({MODEL})"
    print(f"Agente de reportes de {EMPRESA['nombre']} listo en http://localhost:{PUERTO}  |  modo: {modo}")
    print("Ctrl+C para detener.")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
