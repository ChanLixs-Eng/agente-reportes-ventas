# Agente de IA para reportes de ventas e inventario (demo de portafolio)

Agente de chat que responde preguntas de negocio en lenguaje natural con cifras exactas:
"¿cuánto vendimos en noviembre por sucursal?", "top 5 productos del último trimestre",
"¿qué productos están por debajo del stock mínimo?". Cada respuesta viene con su tabla,
un gráfico de barras y la descarga en CSV.

La empresa de la demostración ("Distribuidora Valle Alto", una distribuidora mayorista
boliviana con tres sucursales) es ficticia, igual que sus vendedores, productos y cifras.
El ERP también está simulado: ver [Cómo conectarlo a un ERP real](#cómo-conectarlo-a-un-erp-real).

## Demostración

![Demostración del agente](capturas/demo.jpg)

Arriba: una pregunta en lenguaje natural y su reporte, con las cifras, el gráfico y la tabla calculados por el código. La captura es del modo simulado.

Estado de esta muestra: el modo simulado y las 48 pruebas de exactitud están verificados de punta a punta. El modo con IA necesita credenciales propias y hay que probarlo con ellas antes de usarlo con clientes.

## Qué hace

- Entiende preguntas en español sobre ventas, productos, sucursales, vendedores, stock y margen.
- Ejecuta el reporte que corresponde y contesta en dos o tres frases, indicando el período y los filtros.
- Muestra la tabla completa del reporte y un gráfico de barras (SVG, sin librerías).
- Permite descargar la última tabla en CSV (punto y coma y coma decimal, como lo abre Excel en español).
- Muestra los importes en bolivianos con separador de miles y dos decimales: `Bs 1.234.567,89`.
- Deja a la vista qué reporte y con qué parámetros se calculó cada respuesta.
- Anota cada pregunta y el reporte ejecutado en `registro_consultas.csv`.

Reportes disponibles (son las herramientas del agente):

| Reporte | Qué devuelve |
|---|---|
| `ventas_por_periodo` | Total vendido, unidades, tickets y ticket promedio; opcionalmente mes por mes. |
| `ventas_por_producto` | Ranking de productos (top N) por ventas o por unidades, con su participación. |
| `ventas_por_sucursal` | Ventas y participación de cada sucursal. |
| `ventas_por_vendedor` | Ranking de vendedores. |
| `comparar_periodos` | Dos períodos lado a lado, con la diferencia y la variación porcentual. |
| `stock_actual` | Existencias por producto y sucursal, valorizadas al costo. |
| `productos_bajo_minimo` | Productos por debajo del stock mínimo, unidades faltantes y costo de reponerlas. |
| `rotacion_de_inventario` | Unidades vendidas frente al stock actual y días de cobertura. |
| `margen_por_producto` | Ingresos, costo, margen bruto y margen porcentual. |

Todos devuelven filas estructuradas y un bloque de totales.

## El principio de exactitud

**El modelo de lenguaje nunca hace aritmética.** Solo decide qué reporte pedir y redacta la respuesta.

- Cada suma, promedio, porcentaje y comparación la calcula el código de `reportes.py` con
  `decimal.Decimal` (sin `float`), con redondeo comercial a dos decimales.
- El resultado que recibe el modelo ya trae las cifras escritas (`Bs 212.199,22`, `6,26 %`) y la
  instrucción es copiarlas tal cual. Si una pregunta necesita un número que ningún reporte devuelve,
  el agente debe decirlo en lugar de estimarlo.
- La tabla y el gráfico de la interfaz se dibujan con el resultado del reporte, no con el texto del
  modelo: lo que se ve en la tabla es siempre lo que calculó el código.
- `pruebas_exactitud.py` vuelve a calcular las cifras por un camino independiente y las compara
  con las de los reportes (ver [Pruebas de exactitud](#pruebas-de-exactitud)).

## Archivos

| Archivo | Para qué sirve |
|---|---|
| `agente.py` | Servidor web y lógica del agente: llamadas a Claude, bucle de herramientas, modo simulado e interpretación de períodos. |
| `reportes.py` | Los nueve reportes, calculados con `Decimal`, y sus esquemas estrictos para el modelo. |
| `erp_simulado.py` | Hace el papel del cliente de la API del ERP (`obtener_ventas`, `obtener_productos`, `obtener_stock`...). Incluye el generador de los datos ficticios. |
| `datos_erp.json` | Datos ficticios: 12 meses de ventas (enero a diciembre de 2026, 2.458 líneas), 25 productos, 3 sucursales y 9 vendedores. |
| `pruebas_exactitud.py` | Pruebas de exactitud de los reportes, de la interpretación de períodos y del modo simulado. |
| `web/index.html` | Interfaz: chat, tabla, gráfico y descarga CSV. |
| `requirements.txt` | Única dependencia externa: el SDK de Anthropic. |
| `registro_consultas.csv` | Se crea solo al usar el agente; no se sube al repositorio. |

## Cómo correrlo

Requisitos: Python 3.12 o superior.

Desde la carpeta del proyecto:

```powershell
pip install -r requirements.txt
```

Credenciales de Anthropic (una vez):

```powershell
ant auth login
```

o bien define la variable `ANTHROPIC_API_KEY` con una clave creada en la Consola de Anthropic.
Si no tienes cuenta en la Consola, la demo también corre sin IA: el modo simulado elige el
reporte con reglas y ejecuta exactamente las mismas funciones de cálculo, así que las cifras,
las tablas y los gráficos son los mismos. No necesita credenciales ni instalar el SDK.

```powershell
$env:AGENTE_MODO_SIMULADO = "1"
```

Arrancar:

```powershell
python agente.py
```

Abre http://localhost:8000 en el navegador. Para usar otro puerto: `$env:AGENTE_PUERTO = "8080"`.

## Preguntas de ejemplo

- ¿Cuánto vendimos en noviembre por sucursal?
- Top 5 productos del último trimestre
- Compara octubre con noviembre
- ¿Qué productos están por debajo del stock mínimo?
- ¿Quién fue el mejor vendedor de 2026?
- Margen de los productos de la categoría Bebidas
- Rotación de inventario de Abarrotes
- Ventas por mes del primer semestre
- ¿Cuánto stock hay de arroz en La Paz?
- ¿Cuánto vendimos de aceite del 1 al 15 de marzo?

Cómo se interpretan los períodos (la función `interpretar_periodos` de `agente.py`, con sus pruebas):

| Expresión | Período |
|---|---|
| "noviembre", "marzo de 2026" | El mes calendario; sin año, el más reciente. |
| "de enero a marzo", "del 1 al 15 de marzo", "del 2026-03-01 al 2026-03-15" | El rango indicado, con ambos extremos incluidos. |
| "primer trimestre", "segundo semestre", "2026" | El bloque calendario completo. |
| "este mes / trimestre / año" | Desde su inicio hasta la fecha de corte. |
| "último mes / trimestre / año" | El bloque calendario completo más reciente. |
| "mes pasado", "trimestre anterior" | El bloque previo al que contiene la fecha de corte. |
| "últimos 3 meses", "últimos 7 días" | Tres meses completos; siete días que terminan en la fecha de corte. |

En la demo, "hoy" es la fecha de corte de los datos (31 de diciembre de 2026) y no el reloj del
equipo, para que las mismas preguntas den siempre las mismas respuestas. Si la pregunta no indica
período, se usa el año en curso y la respuesta lo dice.

## Pruebas de exactitud

```powershell
python pruebas_exactitud.py
```

Son 48 pruebas con la biblioteca estándar (`unittest`), sin llamar a la API:

- **Exactitud de los reportes (31 pruebas).** El valor esperado se calcula aparte, leyendo
  `datos_erp.json` directamente y recorriendo las ventas a fuerza bruta, con centavos enteros y
  fracciones exactas en vez de `Decimal`. Cubre totales, tickets, promedios, participaciones,
  rankings, comparaciones (incluida una caída y un período sin ventas), stock, productos bajo
  mínimo, rotación y margen.
- **Interpretación de períodos (8 pruebas).** Meses, rangos, fechas explícitas, trimestres y
  períodos relativos, con dos fechas de referencia distintas.
- **Modo simulado (6 pruebas).** Que cada pregunta de ejemplo llegue a la herramienta y a los
  parámetros correctos, y que la respuesta redactada lleve las cifras exactas.
- **Servidor (3 pruebas).** La página, el chat y las peticiones inválidas, en un puerto libre.

## Cómo conectarlo a un ERP real

En esta demo **no hay ninguna integración real**: `erp_simulado.py` lee `datos_erp.json`.
El resto del proyecto solo conoce sus funciones, así que para conectar el ERP de un cliente
(por ejemplo Contífico) se reemplaza ese único módulo:

1. Reescribir el cuerpo de `obtener_ventas(desde, hasta)`, `obtener_productos()`, `obtener_stock()`,
   `obtener_vendedores()`, `obtener_sucursales()`, `obtener_empresa()` y `periodo_disponible()` para
   que llamen a la API del ERP (autenticación, paginación y reintentos incluidos).
2. Devolver los mismos campos que hoy devuelve el módulo (están documentados en cada función), con
   los importes como texto o `Decimal`, nunca como `float`.
3. Volver a correr `pruebas_exactitud.py` contra una copia de datos reales del cliente para validar
   los reportes antes de entregar.

`reportes.py`, `agente.py` y la interfaz no cambian.

## Detalles técnicos

- Modelo: `claude-opus-5-5` por la API de Anthropic (SDK oficial de Python), con esfuerzo bajo para
  respuestas rápidas y económicas.
- Los reportes son herramientas con esquema estricto: Claude decide cuál llamar y con qué parámetros,
  el código la ejecuta y le devuelve el resultado, con un tope de vueltas por mensaje.
- El prompt del sistema (reglas, sucursales, categorías, vendedores y productos) se envía marcado
  para caché de prompt.
- Se activa la opción de respaldo automático del lado del servidor (`fallbacks`): si el modelo
  principal declina una consulta, la API la reintenta con un modelo alternativo en la misma llamada.
- El historial de cada conversación se mantiene en memoria por sesión y solo se guarda cuando el
  turno termina bien.
- Servidor: `http.server` de la biblioteca estándar. Sin framework web ni librerías de gráficos.
- Los datos ficticios se generan con semilla fija (`python erp_simulado.py --generar`) y el archivo
  resultante está incluido en el repositorio.
- El modo simulado no recuerda el contexto de la conversación: interpreta cada pregunta por separado.

Siguientes pasos para producción (no incluidos en esta demo):

- Cliente real de la API del ERP y caché de consultas para no pedir los mismos datos dos veces.
- Inicio de sesión y permisos por usuario (por ejemplo, que cada sucursal vea solo sus ventas).
- Historial de conversaciones en base de datos en lugar de memoria.
- Costo de ventas histórico: aquí el margen usa el costo unitario actual del maestro de productos.
- Exportación a Excel o PDF y envío programado de reportes.

## Autor y licencia

Desarrollado por **Juan Luis Barrancos** ([GitHub](https://github.com/ChanLixs-Eng) · [LinkedIn](https://www.linkedin.com/in/juan-luis-barrancos-878686290)).

© 2026 Juan Luis Barrancos. Todos los derechos reservados.

Este repositorio es una muestra de portafolio. Puedes ver el código y ejecutarlo para evaluarlo, pero no está permitido copiarlo, modificarlo, redistribuirlo ni usarlo en otros proyectos sin autorización escrita del autor. El detalle está en el archivo [LICENSE](LICENSE).

¿Necesitas un agente de reportes como este para tu negocio? Escríbeme por LinkedIn.
