# ENDUTIH — Procesamiento longitudinal de microdatos 2015–2025

## Descripción

Este proyecto tiene como objetivo construir un programa reproducible para procesar microdatos de la **Encuesta Nacional sobre Disponibilidad y Uso de Tecnologías de la Información en los Hogares (ENDUTIH)** del INEGI.

El propósito principal es obtener resultados estadísticos a partir de datos oficiales, sin inventar cifras, conservando trazabilidad entre:

- los microdatos originales;
- las variables del cuestionario;
- los factores de expansión;
- los resultados calculados por el programa; y
- los tabulados oficiales publicados por INEGI.

El análisis se concentra inicialmente en dos temas:

1. **Redes sociales** — pregunta equivalente a “¿Qué redes sociales utiliza?”.
2. **Uso de dispositivos inteligentes (IoT)** — **Sección IX, pregunta 9.1**.

El proyecto contempla los años **2015 a 2025**, respetando que algunas preguntas, opciones o nombres de variables pueden no existir en todos los años.

## Objetivo general

Desarrollar un programa en Python capaz de leer los microdatos ENDUTIH de cada año, identificar y homologar variables relevantes, contar registros de muestra, aplicar el factor de expansión oficial, calcular estimaciones y porcentajes, generar archivos CSV comparables entre años y validar los resultados contra tabulados oficiales del INEGI.

## Fuente de datos

Los datos provienen de la página oficial de ENDUTIH del INEGI:

- Microdatos
- Cuestionarios
- Diccionarios de datos
- Catálogos
- Tabulados predefinidos

Los microdatos son la fuente principal para el procesamiento. Los tabulados oficiales se utilizan como **datos de control** para comprobar que las estimaciones calculadas por el programa coincidan con los resultados publicados.

## Archivo de control confirmado para IoT 2025

Para la pregunta 9.1 se identificó el archivo:

```text
2025_u2ed901.xlsx
```

Título del tabulado:

> Personas usuarias de dispositivos inteligentes conectados a internet o a una red local, por entidad federativa, según tipo de equipo, 2025.

Este archivo contiene resultados oficiales por entidad federativa y tipo de equipo, incluyendo cifras absolutas y porcentajes.

Debe utilizarse como referencia para validar los resultados obtenidos desde los microdatos.

## Tema 1 — Redes sociales

El objetivo es identificar y procesar la pregunta equivalente a:

> ¿Qué redes sociales utiliza?

La pregunta es de **respuesta múltiple**, por lo que una misma persona puede utilizar varias redes sociales.

Ejemplos de categorías que pueden aparecer según el año:

- Facebook
- X / Twitter
- Instagram
- LinkedIn
- Snapchat
- WhatsApp
- YouTube
- Pinterest
- Messenger
- TikTok
- Otras

### Consideración longitudinal

Los nombres de las variables pueden cambiar entre años.

Por esta razón, el programa no debe depender únicamente de un nombre como:

```text
P7_16_1
```

Se debe mantener un **catálogo de homologación**, por ejemplo:

```csv
anio,variable_original,categoria_homologada
2017,P7_13_1,Facebook
2018,P7_14_1,Facebook
2023,P7_16_1,Facebook
2025,P7_16_1,Facebook
```

Si una opción no fue preguntada en determinado año, debe marcarse como:

```text
no_disponible
```

y nunca interpretarse como cero.

## Tema 2 — Dispositivos inteligentes (IoT)

El segundo análisis corresponde a:

> SECCIÓN IX. USO DE DISPOSITIVOS INTELIGENTES (IoT)

Pregunta 9.1:

> En los últimos tres meses, de los siguientes dispositivos inteligentes conectados a internet o a una red local, ¿ha utilizado...?

Las categorías incluyen dispositivos como:

- bocina o asistente del hogar;
- sistemas de videovigilancia;
- puertas o ventanas con cerrado digital;
- termostatos o dispositivos de ahorro de energía;
- luces o interruptores inteligentes;
- conexiones eléctricas inteligentes;
- electrodomésticos;
- dispositivos de entretenimiento;
- automóvil o camioneta conectada;
- otros dispositivos.

También es una pregunta de **respuesta múltiple**.

El análisis debe realizarse únicamente en los años en los que la pregunta exista en los microdatos.

## Diferencia entre hogares y personas

Es importante no mezclar dos conceptos distintos.

### Disponibilidad en el hogar

Ejemplo de tabulado:

> Hogares que disponen de dispositivos inteligentes conectados a internet o a una red local.

Unidad de análisis:

```text
hogar
```

### Uso por personas

Ejemplo:

> Personas usuarias de dispositivos inteligentes conectados a internet o a una red local.

Unidad de análisis:

```text
persona
```

La pregunta 9.1 pertenece al segundo caso.

Por lo tanto, para estudiar el uso de IoT se deben procesar los microdatos de **personas usuarias**, no únicamente los de equipamiento del hogar.

## Cálculos principales

Para cada opción se deben producir al menos los siguientes indicadores.

### 1. Registros de muestra

Número real de filas del archivo que cumplen la condición.

Ejemplo conceptual:

```text
P9_1_1 = 1
```

Resultado:

```text
registros_muestra_si
```

Este valor representa personas entrevistadas dentro de la muestra.

### 2. Estimación expandida

Se obtiene utilizando el factor de expansión correspondiente a personas.

Ejemplo conceptual:

```text
estimacion_expandida_si = suma(FAC_PER)
```

sobre los registros donde la respuesta es afirmativa.

Este resultado representa una estimación de población, no el número de filas del archivo.

### 3. Porcentaje

Se calculará usando el denominador correcto para cada pregunta.

```text
porcentaje =
estimacion_expandida_si
----------------------- × 100
denominador_expandido
```

El denominador deberá definirse a partir del universo válido de la pregunta y verificarse en el cuestionario y diccionario de datos de cada año.

## Registros de muestra vs. población estimada

Estos valores no deben confundirse.

Ejemplo:

```text
registros_muestra_si = 8,000
estimacion_expandida_si = 25,345,341
```

Los 8,000 son registros reales de encuesta.

Los 25,345,341 serían la población estimada después de aplicar el factor de expansión.

El CSV final debe conservar ambos valores para demostrar el origen del resultado.

## Validación

Los resultados obtenidos desde los microdatos deben compararse con tabulados oficiales.

Ejemplo para IoT 2025:

```text
Microdatos
    ↓
selección de P9_1_x
    ↓
aplicación de FAC_PER
    ↓
estimación calculada
    ↓
comparación
    ↓
2025_u2ed901.xlsx
```

La diferencia entre el resultado calculado y el tabulado oficial debe registrarse.

Idealmente:

```text
diferencia_absoluta ≈ 0
```

Puede haber pequeñas diferencias si INEGI aplica redondeos en la publicación.

## Estructura propuesta del proyecto

```text
endutih-procesamiento/
│
├── README.md
├── requirements.txt
├── src/
│   ├── main.py
│   ├── cargar_microdatos.py
│   ├── homologar_variables.py
│   ├── calcular_estimaciones.py
│   └── validar_tabulados.py
├── config/
│   └── homologacion_variables.csv
├── data/
│   ├── raw/
│   │   ├── 2015/
│   │   ├── 2016/
│   │   ├── ...
│   │   └── 2025/
│   └── tabulados/
│       └── 2025_u2ed901.xlsx
└── output/
    ├── resultados_redes_sociales.csv
    ├── resultados_iot.csv
    ├── resultados_endutih_combinados.csv
    └── validacion_tabulados.csv
```

## Formato propuesto del CSV final

El archivo de resultados debe utilizar formato largo.

```text
anio
tema
seccion
pregunta
variable_original
categoria
disponible_en_anio
codigo_afirmativo
registros_muestra_si
registros_muestra_validos
estimacion_expandida_si
denominador_expandido
porcentaje
factor_expansion
archivo_origen
tabulado_control
valor_oficial
diferencia
nota_comparabilidad
```

Ejemplo conceptual:

```csv
anio,tema,seccion,variable_original,categoria,registros_muestra_si,estimacion_expandida_si,porcentaje
2025,iot,9.1,P9_1_1,Bocina o asistente del hogar,XXXX,25345341,56.5
```

## Archivos de salida previstos

```text
resultados_redes_sociales_2015_2025.csv
resultados_iot.csv
resultados_endutih_combinados.csv
validacion_tabulados.csv
```

## Flujo de procesamiento

```text
Microdatos INEGI
      │
      ▼
Detección de año y archivo
      │
      ▼
Identificación de variables
      │
      ▼
Homologación entre años
      │
      ▼
Filtrado del universo válido
      │
      ▼
Conteo de registros
      │
      ▼
Aplicación de factor de expansión
      │
      ▼
Cálculo de porcentajes
      │
      ▼
Generación de CSV
      │
      ▼
Validación con tabulados oficiales
```

## Principios del proyecto

### No inventar datos

Todos los resultados deben provenir de microdatos oficiales de INEGI o de tabulados oficiales utilizados para validación.

### Mantener trazabilidad

Cada resultado debe indicar año, archivo de origen, variable original, factor utilizado, categoría, universo y método de cálculo.

### No asumir que una variable inexistente equivale a cero

Si una pregunta o categoría no existía en determinado año:

```text
disponible_en_anio = false
```

### No mezclar unidades de análisis

Debe distinguirse siempre entre:

```text
hogares
```

y:

```text
personas
```

## Tecnologías propuestas

- Python 3.11+
- pandas
- openpyxl
- pathlib
- csv
- zipfile

Opcionalmente:

- pyarrow
- numpy

## Ejecución prevista

Una vez terminado el programa:

```bash
python src/main.py --input data/raw --output output
```

Para procesar únicamente un año:

```bash
python src/main.py --anio 2025
```

Para procesar solo IoT:

```bash
python src/main.py --tema iot
```

Para redes sociales:

```bash
python src/main.py --tema redes_sociales
```

## Estado actual

Actualmente el proyecto se encuentra en la etapa de:

```text
identificación y validación de fuentes
```

Ya se confirmó un tabulado oficial útil para validar la pregunta 9.1 de ENDUTIH 2025:

```text
2025_u2ed901.xlsx
```

El siguiente paso es reunir los microdatos y diccionarios correspondientes a los años que serán procesados, identificar las variables exactas de cada edición y construir el catálogo de homologación.

## Siguiente etapa

1. Descargar los microdatos ENDUTIH disponibles para 2015–2025.
2. Identificar las tablas de personas que contienen las variables relevantes.
3. Registrar nombres y códigos de variables por año.
4. Construir `homologacion_variables.csv`.
5. Implementar el procesamiento.
6. Generar los CSV.
7. Comparar 2025 con `2025_u2ed901.xlsx`.
8. Documentar cualquier diferencia o cambio metodológico entre años.

## Resultado esperado

El proyecto deberá permitir demostrar claramente que:

> Los resultados no fueron inventados ni capturados manualmente; fueron calculados mediante un programa reproducible a partir de microdatos oficiales de la ENDUTIH y validados con tabulados publicados por el INEGI.
