#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ENDUTIH 2025 - Telefonía celular

Este programa calcula dos cosas distintas:

1) CONTROL OFICIAL DEL TABULADO INEGI
   Reproduce el total de "Personas usuarias de telefonía celular, según tipo de equipo"
   usando la base individual ti25usu2.dbf:
       EDAD >= 6, P8_1 == 1, P8_3 == 1, ponderado por FAC_PER.
   También reproduce las categorías de P8_4_1 / P8_4_2.

2) ESTIMACIONES DERIVADAS POR HOGAR con la combinación solicitada:
       3.2 + 3.5 + 4.1 opción 6 + 4.1.6.1
   Microdatos:
       3.2  -> ti25res.dbf: cada registro es una persona; se cuenta por hogar.
       3.5  -> ti25res.dbf: EDAD.
       4.1 opción 6 -> ti25hog.dbf: P4_1_6.
       4.1.6.1 -> ti25hog.dbf: P4_1_6_1 (cantidad de celulares del hogar).
       factor -> ti25hog.dbf: FAC_HOG.

IMPORTANTE: el cálculo por hogar es un proxy y no identifica propietarios ni líneas/SIM.
No se calibra ni se fuerza para igualar el tabulado oficial.

Uso:
    python endutih2025_celulares.py /ruta/a/carpeta_con_dbf
    python endutih2025_celulares.py /ruta/a/microdatos.zip
    python endutih2025_celulares.py microdatos.zip --output-json resultado.json

No requiere pandas ni librerías externas.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import struct
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple


# Valores del tabulado ENDUTIH 2025: 2025_u1na686
INEGI_REFERENCIA_2025 = {
    "total": 103_188_120,
    "solo_celular_comun": 3_028_917,
    "solo_smartphone": 100_048_529,
    "ambos_tipos": 110_674,
}

ARCHIVOS_REQUERIDOS = ("ti25hog.dbf", "ti25res.dbf", "ti25usu2.dbf")


@dataclass(frozen=True)
class DBFField:
    name: str
    field_type: str
    length: int
    decimals: int
    offset: int  # offset dentro del registro, incluyendo byte de borrado en posición 0


@dataclass(frozen=True)
class DBFMeta:
    num_records: int
    header_length: int
    record_length: int
    fields: Tuple[DBFField, ...]


def _decode_ascii(raw: bytes) -> str:
    # Los campos que necesitamos son identificadores/códigos numéricos; latin-1 es seguro.
    return raw.decode("latin-1", errors="replace").strip()


def _parse_value(raw: bytes, field: DBFField):
    text = _decode_ascii(raw)
    if text == "":
        return None
    t = field.field_type.upper()
    if t in {"N", "F"}:
        try:
            if field.decimals:
                return float(text)
            return int(text)
        except ValueError:
            return None
    if t == "L":
        return text.upper() in {"Y", "T", "1", "S"}
    return text


def read_dbf_meta(fh) -> DBFMeta:
    """Lee el encabezado DBF y deja el cursor al inicio de los registros."""
    header = fh.read(32)
    if len(header) != 32:
        raise ValueError("Archivo DBF inválido: encabezado incompleto")

    num_records = struct.unpack("<I", header[4:8])[0]
    header_length = struct.unpack("<H", header[8:10])[0]
    record_length = struct.unpack("<H", header[10:12])[0]

    fields: List[DBFField] = []
    offset = 1  # primer byte del registro es indicador de borrado

    while True:
        first = fh.read(1)
        if not first:
            raise ValueError("Archivo DBF inválido: no se encontró fin de descriptores")
        if first == b"\r":
            break
        rest = fh.read(31)
        if len(rest) != 31:
            raise ValueError("Archivo DBF inválido: descriptor de campo incompleto")
        desc = first + rest
        name = desc[0:11].split(b"\x00", 1)[0].decode("latin-1", errors="replace").strip()
        field_type = chr(desc[11])
        length = desc[16]
        decimals = desc[17]
        fields.append(DBFField(name=name, field_type=field_type, length=length,
                               decimals=decimals, offset=offset))
        offset += length

    # Algunos DBF incluyen bytes adicionales en el encabezado. Saltar exactamente al data offset.
    current = fh.tell()
    if current < header_length:
        to_skip = header_length - current
        skipped = fh.read(to_skip)
        if len(skipped) != to_skip:
            raise ValueError("Archivo DBF inválido: encabezado truncado")
    elif current > header_length:
        raise ValueError(
            f"Archivo DBF inválido: descriptor excede header_length ({current}>{header_length})"
        )

    return DBFMeta(
        num_records=num_records,
        header_length=header_length,
        record_length=record_length,
        fields=tuple(fields),
    )


def iter_dbf(path: Path, selected_fields: Sequence[str]) -> Iterator[Dict[str, object]]:
    """Itera registros activos del DBF y devuelve solamente selected_fields."""
    wanted = set(selected_fields)
    with path.open("rb") as fh:
        meta = read_dbf_meta(fh)
        by_name = {field.name.upper(): field for field in meta.fields}
        missing = [name for name in selected_fields if name.upper() not in by_name]
        if missing:
            raise KeyError(f"{path.name}: faltan campos requeridos: {', '.join(missing)}")
        selected = [(name, by_name[name.upper()]) for name in selected_fields]

        for _ in range(meta.num_records):
            raw = fh.read(meta.record_length)
            if len(raw) < meta.record_length:
                break
            if raw[0:1] == b"*":  # registro borrado
                continue
            row: Dict[str, object] = {}
            for out_name, field in selected:
                start = field.offset
                end = start + field.length
                row[out_name] = _parse_value(raw[start:end], field)
            yield row


def household_key(row: Mapping[str, object]) -> Tuple[str, str, str]:
    def s(name: str) -> str:
        v = row.get(name)
        return "" if v is None else str(v).strip()
    return (s("UPM"), s("VIV_SEL"), s("HOGAR"))


def _as_int(value, default: Optional[int] = None) -> Optional[int]:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def localizar_archivos(source: Path) -> Tuple[Dict[str, Path], Optional[tempfile.TemporaryDirectory]]:
    """Localiza los tres DBF requeridos en una carpeta o ZIP. Devuelve paths y tempdir."""
    source = source.expanduser().resolve()
    temp: Optional[tempfile.TemporaryDirectory] = None

    if source.is_dir():
        found: Dict[str, Path] = {}
        for p in source.rglob("*.dbf"):
            name = p.name.lower()
            if name in ARCHIVOS_REQUERIDOS:
                found[name] = p
        missing = [n for n in ARCHIVOS_REQUERIDOS if n not in found]
        if missing:
            raise FileNotFoundError(
                "No se encontraron los DBF requeridos en la carpeta: " + ", ".join(missing)
            )
        return found, None

    if source.is_file() and source.suffix.lower() == ".zip":
        temp = tempfile.TemporaryDirectory(prefix="endutih2025_")
        outdir = Path(temp.name)
        found = {}
        with zipfile.ZipFile(source, "r") as zf:
            members = {Path(n).name.lower(): n for n in zf.namelist() if not n.endswith("/")}
            missing = [n for n in ARCHIVOS_REQUERIDOS if n not in members]
            if missing:
                temp.cleanup()
                raise FileNotFoundError(
                    "El ZIP no contiene los DBF requeridos: " + ", ".join(missing)
                )
            for name in ARCHIVOS_REQUERIDOS:
                member = members[name]
                target = outdir / name
                with zf.open(member, "r") as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                found[name] = target
        return found, temp

    raise FileNotFoundError("La fuente debe ser una carpeta con los DBF o un archivo .zip")


def calcular_control_oficial(usu2_path: Path) -> Dict[str, int]:
    """Replica el tabulado de personas usuarias de telefonía celular."""
    fields = ["EDAD", "P8_1", "P8_3", "P8_4_1", "P8_4_2", "FAC_PER"]
    total = solo_comun = solo_smart = ambos = sin_tipo = 0
    registros_muestra = 0

    for r in iter_dbf(usu2_path, fields):
        edad = _as_int(r["EDAD"])
        fac = _as_int(r["FAC_PER"], 0) or 0
        if edad is None or edad < 6:
            continue
        if str(r["P8_1"] or "").strip() != "1":
            continue
        if str(r["P8_3"] or "").strip() != "1":
            continue

        registros_muestra += 1
        total += fac
        comun = str(r["P8_4_1"] or "").strip() == "1"
        smart = str(r["P8_4_2"] or "").strip() == "1"
        if comun and smart:
            ambos += fac
        elif comun:
            solo_comun += fac
        elif smart:
            solo_smart += fac
        else:
            sin_tipo += fac

    return {
        "registros_muestra": registros_muestra,
        "total": total,
        "solo_celular_comun": solo_comun,
        "solo_smartphone": solo_smart,
        "ambos_tipos": ambos,
        "sin_tipo_clasificado": sin_tipo,
    }


def calcular_proxy_hogar(hog_path: Path, res_path: Path) -> Dict[str, int | float]:
    """
    Calcula tres magnitudes derivadas del hogar:
      A) personas_6mas_en_hogares_con_celular: regla propuesta "si hay celular, todos 6+ tienen línea".
      B) personas_proxy_min: proxy conservador min(personas 6+, celulares disponibles).
      C) celulares_disponibles: número de equipos celulares disponibles, expandido.

    Todas se ponderan con FAC_HOG.
    """
    personas_6mas: Dict[Tuple[str, str, str], int] = {}
    for r in iter_dbf(res_path, ["UPM", "VIV_SEL", "HOGAR", "EDAD"]):
        edad = _as_int(r["EDAD"])
        if edad is not None and edad >= 6:
            key = household_key(r)
            personas_6mas[key] = personas_6mas.get(key, 0) + 1

    total_todos_si_hay = 0
    total_proxy_min = 0
    total_celulares = 0
    hogares_muestra_con_cel = 0
    hogares_muestra_sin_cel = 0
    hogares_muestra_cantidad_faltante = 0
    hogares_muestra_cel_mayor_personas = 0
    personas_muestra_6mas = 0

    for h in iter_dbf(
        hog_path,
        ["UPM", "VIV_SEL", "HOGAR", "P4_1_6", "P4_1_6_1", "FAC_HOG"],
    ):
        key = household_key(h)
        n6 = personas_6mas.get(key, 0)
        personas_muestra_6mas += n6
        fac = _as_int(h["FAC_HOG"], 0) or 0
        dispone = str(h["P4_1_6"] or "").strip() == "1"

        if not dispone:
            hogares_muestra_sin_cel += 1
            continue

        hogares_muestra_con_cel += 1
        ncel = _as_int(h["P4_1_6_1"])
        if ncel is None:
            hogares_muestra_cantidad_faltante += 1
            continue
        if ncel < 0:
            continue

        # Regla propuesta por el usuario: si el hogar tiene celular, todos los 6+ se cuentan.
        total_todos_si_hay += n6 * fac

        # Proxy conservador: no asigna más personas que equipos disponibles.
        total_proxy_min += min(n6, ncel) * fac

        # Total de aparatos, no de personas ni líneas.
        total_celulares += ncel * fac

        if ncel > n6:
            hogares_muestra_cel_mayor_personas += 1

    return {
        "personas_6mas_en_hogares_con_celular": total_todos_si_hay,
        "personas_proxy_min_personas_celulares": total_proxy_min,
        "celulares_disponibles_en_hogares": total_celulares,
        "hogares_muestra_con_celular": hogares_muestra_con_cel,
        "hogares_muestra_sin_celular": hogares_muestra_sin_cel,
        "hogares_muestra_cantidad_celular_faltante": hogares_muestra_cantidad_faltante,
        "hogares_muestra_con_mas_celulares_que_personas_6mas": hogares_muestra_cel_mayor_personas,
        "personas_muestra_6mas_contadas": personas_muestra_6mas,
    }


def comparar(valor: int, referencia: int) -> Dict[str, int | float | bool]:
    dif = valor - referencia
    pct = (dif / referencia * 100.0) if referencia else 0.0
    return {
        "valor": valor,
        "referencia": referencia,
        "diferencia": dif,
        "diferencia_pct": pct,
        "coincide": valor == referencia,
    }


def fmt(n: int | float) -> str:
    if isinstance(n, float) and not n.is_integer():
        return f"{n:,.4f}"
    return f"{int(n):,}"


def imprimir_resultados(control: Mapping[str, int], proxy: Mapping[str, int | float]) -> None:
    print("\n=== ENDUTIH 2025 | CONTROL OFICIAL DEL TABULADO ===")
    print("Filtro: EDAD >= 6, P8_1=1 y P8_3=1; expansión con FAC_PER")
    for key, etiqueta in [
        ("total", "Total personas usuarias"),
        ("solo_celular_comun", "Solo celular común"),
        ("solo_smartphone", "Solo smartphone"),
        ("ambos_tipos", "Ambos tipos"),
    ]:
        ref = INEGI_REFERENCIA_2025[key]
        val = int(control[key])
        estado = "OK" if val == ref else "NO COINCIDE"
        print(f"{etiqueta:28s}: {fmt(val):>15s} | INEGI {fmt(ref):>15s} | {estado}")
    if control.get("sin_tipo_clasificado", 0):
        print(f"Sin tipo clasificado          : {fmt(int(control['sin_tipo_clasificado']))}")

    print("\n=== COMBINACIÓN SOLICITADA: 3.2 + 3.5 + 4.1(6) + 4.1.6.1 ===")
    print("3.2 = contar registros de ti25res por hogar; 3.5 = EDAD >= 6")
    print("4.1(6) = P4_1_6; 4.1.6.1 = P4_1_6_1; expansión = FAC_HOG")
    print(f"Regla 'si hay celular, todos 6+': {fmt(proxy['personas_6mas_en_hogares_con_celular'])}")
    print(f"Proxy conservador min(6+,cel):  {fmt(proxy['personas_proxy_min_personas_celulares'])}")
    print(f"Celulares disponibles (equipos): {fmt(proxy['celulares_disponibles_en_hogares'])}")

    target = INEGI_REFERENCIA_2025["total"]
    for key, label in [
        ("personas_6mas_en_hogares_con_celular", "Todos 6+ si hay celular"),
        ("personas_proxy_min_personas_celulares", "Proxy min(personas, celulares)"),
    ]:
        c = comparar(int(proxy[key]), target)
        print(
            f"Comparación {label:29s}: diferencia {fmt(c['diferencia'])} "
            f"({c['diferencia_pct']:+.4f} %)"
        )

    print("\nDiagnóstico de muestra:")
    print(f"  hogares con celular: {fmt(proxy['hogares_muestra_con_celular'])}")
    print(f"  hogares sin celular: {fmt(proxy['hogares_muestra_sin_celular'])}")
    print(f"  hogares con cantidad faltante: {fmt(proxy['hogares_muestra_cantidad_celular_faltante'])}")
    print(
        "  hogares con más celulares que personas 6+: "
        f"{fmt(proxy['hogares_muestra_con_mas_celulares_que_personas_6mas'])}"
    )


def guardar_csv(path: Path, control: Mapping[str, int], proxy: Mapping[str, int | float]) -> None:
    """Exporta los resultados a un CSV de dos columnas: metrica, valor."""
    ref = INEGI_REFERENCIA_2025
    filas = [
        ("seccion", "metrica", "valor", "referencia_inegi", "diferencia", "diferencia_pct"),
        # --- Control oficial ---
        ("control_oficial", "total_personas_usuarias",
         control["total"], ref["total"],
         control["total"] - ref["total"],
         round((control["total"] - ref["total"]) / ref["total"] * 100, 4)),
        ("control_oficial", "solo_celular_comun",
         control["solo_celular_comun"], ref["solo_celular_comun"],
         control["solo_celular_comun"] - ref["solo_celular_comun"],
         round((control["solo_celular_comun"] - ref["solo_celular_comun"]) / ref["solo_celular_comun"] * 100, 4)),
        ("control_oficial", "solo_smartphone",
         control["solo_smartphone"], ref["solo_smartphone"],
         control["solo_smartphone"] - ref["solo_smartphone"],
         round((control["solo_smartphone"] - ref["solo_smartphone"]) / ref["solo_smartphone"] * 100, 4)),
        ("control_oficial", "ambos_tipos",
         control["ambos_tipos"], ref["ambos_tipos"],
         control["ambos_tipos"] - ref["ambos_tipos"],
         round((control["ambos_tipos"] - ref["ambos_tipos"]) / ref["ambos_tipos"] * 100, 4)),
        # --- Proxy hogar ---
        ("proxy_hogar", "personas_6mas_en_hogares_con_celular",
         proxy["personas_6mas_en_hogares_con_celular"], ref["total"],
         int(proxy["personas_6mas_en_hogares_con_celular"]) - ref["total"],
         round((int(proxy["personas_6mas_en_hogares_con_celular"]) - ref["total"]) / ref["total"] * 100, 4)),
        ("proxy_hogar", "personas_proxy_min_personas_celulares",
         proxy["personas_proxy_min_personas_celulares"], ref["total"],
         int(proxy["personas_proxy_min_personas_celulares"]) - ref["total"],
         round((int(proxy["personas_proxy_min_personas_celulares"]) - ref["total"]) / ref["total"] * 100, 4)),
        ("proxy_hogar", "celulares_disponibles_en_hogares",
         proxy["celulares_disponibles_en_hogares"], "", "", ""),
        # --- Diagnóstico muestra ---
        ("diagnostico_muestra", "hogares_con_celular",
         proxy["hogares_muestra_con_celular"], "", "", ""),
        ("diagnostico_muestra", "hogares_sin_celular",
         proxy["hogares_muestra_sin_celular"], "", "", ""),
        ("diagnostico_muestra", "hogares_cantidad_celular_faltante",
         proxy["hogares_muestra_cantidad_celular_faltante"], "", "", ""),
        ("diagnostico_muestra", "hogares_con_mas_celulares_que_personas_6mas",
         proxy["hogares_muestra_con_mas_celulares_que_personas_6mas"], "", "", ""),
        ("diagnostico_muestra", "personas_muestra_6mas_contadas",
         proxy["personas_muestra_6mas_contadas"], "", "", ""),
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerows(filas)
    print(f"\nCSV guardado en: {path}")



def guardar_detalle_hogares_csv(
    path: Path,
    hog_path: Path,
    res_path: Path,
    usu2_path: Path,
) -> Dict[str, int]:
    """
    Exporta una fila por hogar de la muestra con:
      - identificador del hogar (UPM + VIV_SEL + HOGAR),
      - personas de 6 años o más,
      - disponibilidad y cantidad de equipos celulares del hogar,
      - proxies derivados por hogar,
      - contribución del registro individual al total oficial de usuarios INEGI.

    IMPORTANTE: P4_1_6_1 es cantidad de EQUIPOS celulares, no líneas/SIM.
    La columna numero_lineas_proxy_1_equipo_1_linea es solo una aproximación explícita.
    La suma de contribucion_inegi_usuarios debe reproducir 103,188,120.
    """
    # 1) Personas de 6+ por hogar (3.2 + 3.5).
    personas_6mas: Dict[Tuple[str, str, str], int] = {}
    personas_total: Dict[Tuple[str, str, str], int] = {}
    for r in iter_dbf(res_path, ["UPM", "VIV_SEL", "HOGAR", "EDAD"]):
        key = household_key(r)
        personas_total[key] = personas_total.get(key, 0) + 1
        edad = _as_int(r["EDAD"])
        if edad is not None and edad >= 6:
            personas_6mas[key] = personas_6mas.get(key, 0) + 1

    # 2) Contribución individual al tabulado oficial por hogar.
    #    Normalmente hay una persona elegida por hogar; agregamos por llave para robustez.
    oficial_por_hogar: Dict[Tuple[str, str, str], Dict[str, object]] = {}
    campos_usu = [
        "UPM", "VIV_SEL", "HOGAR", "EDAD", "P8_1", "P8_3",
        "P8_4_1", "P8_4_2", "FAC_PER"
    ]
    for r in iter_dbf(usu2_path, campos_usu):
        key = household_key(r)
        edad = _as_int(r["EDAD"])
        fac_per = _as_int(r["FAC_PER"], 0) or 0
        es_usuario = (
            edad is not None and edad >= 6
            and str(r["P8_1"] or "").strip() == "1"
            and str(r["P8_3"] or "").strip() == "1"
        )
        comun = str(r["P8_4_1"] or "").strip() == "1"
        smart = str(r["P8_4_2"] or "").strip() == "1"
        if es_usuario:
            if comun and smart:
                tipo = "ambos_tipos"
            elif comun:
                tipo = "solo_celular_comun"
            elif smart:
                tipo = "solo_smartphone"
            else:
                tipo = "sin_tipo_clasificado"
        else:
            tipo = "no_usuario_oficial"

        d = oficial_por_hogar.setdefault(key, {
            "registros_persona_elegida": 0,
            "usuario_oficial_muestra": 0,
            "contribucion_inegi_usuarios": 0,
            "edad_persona_elegida": "",
            "tipo_equipo_oficial": "",
        })
        d["registros_persona_elegida"] = int(d["registros_persona_elegida"]) + 1
        if d["edad_persona_elegida"] == "" and edad is not None:
            d["edad_persona_elegida"] = edad
        if es_usuario:
            d["usuario_oficial_muestra"] = int(d["usuario_oficial_muestra"]) + 1
            d["contribucion_inegi_usuarios"] = int(d["contribucion_inegi_usuarios"]) + fac_per
            if not d["tipo_equipo_oficial"]:
                d["tipo_equipo_oficial"] = tipo

    encabezado = [
        "id_hogar", "UPM", "VIV_SEL", "HOGAR",
        "FAC_HOG",
        "personas_total_muestra_hogar",
        "personas_6_mas_muestra_hogar",
        "hay_personas_6_mas",
        "dispone_celular_hogar_P4_1_6",
        "numero_equipos_celulares_hogar_P4_1_6_1",
        "numero_lineas_proxy_1_equipo_1_linea",
        "hogar_con_celular_y_personas_6_mas",
        "proxy_personas_con_celular_min",
        "equipos_excedentes_sobre_personas_6_mas",
        "mas_equipos_que_personas_6_mas",
        "clasificacion_equipos_vs_personas_6_mas",
        "personas_6_mas_expandidas",
        "equipos_celulares_expandidos",
        "proxy_personas_con_celular_expandidas",
        "edad_persona_elegida",
        "usuario_oficial_muestra_P8_1_P8_3",
        "tipo_equipo_oficial_P8_4",
        "contribucion_inegi_usuarios_FAC_PER",
    ]

    path.parent.mkdir(parents=True, exist_ok=True)
    suma_oficial = 0
    suma_equipos = 0
    suma_proxy = 0
    filas = 0

    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=encabezado)
        writer.writeheader()

        for h in iter_dbf(
            hog_path,
            ["UPM", "VIV_SEL", "HOGAR", "P4_1_6", "P4_1_6_1", "FAC_HOG"],
        ):
            key = household_key(h)
            upm, viv_sel, hogar = key
            id_hogar = "|".join(key)
            fac_hog = _as_int(h["FAC_HOG"], 0) or 0
            n_total = personas_total.get(key, 0)
            n6 = personas_6mas.get(key, 0)
            dispone = str(h["P4_1_6"] or "").strip() == "1"
            ncel_raw = _as_int(h["P4_1_6_1"])
            ncel = ncel_raw if (dispone and ncel_raw is not None and ncel_raw >= 0) else 0

            proxy_min = min(n6, ncel) if dispone else 0
            excedentes = max(ncel - n6, 0) if dispone else 0
            if not dispone:
                clasif = "sin_celular"
            elif ncel < n6:
                clasif = "menos_equipos_que_personas_6_mas"
            elif ncel == n6:
                clasif = "igual_equipos_y_personas_6_mas"
            else:
                clasif = "mas_equipos_que_personas_6_mas"

            od = oficial_por_hogar.get(key, {})
            contrib = int(od.get("contribucion_inegi_usuarios", 0) or 0)

            fila = {
                "id_hogar": id_hogar,
                "UPM": upm,
                "VIV_SEL": viv_sel,
                "HOGAR": hogar,
                "FAC_HOG": fac_hog,
                "personas_total_muestra_hogar": n_total,
                "personas_6_mas_muestra_hogar": n6,
                "hay_personas_6_mas": 1 if n6 > 0 else 0,
                "dispone_celular_hogar_P4_1_6": 1 if dispone else 0,
                "numero_equipos_celulares_hogar_P4_1_6_1": ncel if dispone else 0,
                "numero_lineas_proxy_1_equipo_1_linea": ncel if dispone else 0,
                "hogar_con_celular_y_personas_6_mas": 1 if (dispone and n6 > 0) else 0,
                "proxy_personas_con_celular_min": proxy_min,
                "equipos_excedentes_sobre_personas_6_mas": excedentes,
                "mas_equipos_que_personas_6_mas": 1 if ncel > n6 else 0,
                "clasificacion_equipos_vs_personas_6_mas": clasif,
                "personas_6_mas_expandidas": n6 * fac_hog,
                "equipos_celulares_expandidos": ncel * fac_hog,
                "proxy_personas_con_celular_expandidas": proxy_min * fac_hog,
                "edad_persona_elegida": od.get("edad_persona_elegida", ""),
                "usuario_oficial_muestra_P8_1_P8_3": od.get("usuario_oficial_muestra", 0),
                "tipo_equipo_oficial_P8_4": od.get("tipo_equipo_oficial", ""),
                "contribucion_inegi_usuarios_FAC_PER": contrib,
            }
            writer.writerow(fila)
            filas += 1
            suma_oficial += contrib
            suma_equipos += ncel * fac_hog
            suma_proxy += proxy_min * fac_hog

    print(f"\nCSV detallado por hogar guardado en: {path}")
    print(f"  Filas (hogares muestra): {fmt(filas)}")
    print(f"  Suma contribución oficial usuarios: {fmt(suma_oficial)} "
          f"| INEGI {fmt(INEGI_REFERENCIA_2025['total'])} "
          f"| {'OK' if suma_oficial == INEGI_REFERENCIA_2025['total'] else 'NO COINCIDE'}")
    print(f"  Suma equipos celulares expandidos: {fmt(suma_equipos)}")
    print(f"  Suma proxy min expandido: {fmt(suma_proxy)}")

    return {
        "filas_hogares": filas,
        "suma_contribucion_inegi_usuarios": suma_oficial,
        "suma_equipos_celulares_expandidos": suma_equipos,
        "suma_proxy_personas_con_celular_expandidas": suma_proxy,
    }

def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Procesa microdatos ENDUTIH 2025 y valida telefonía celular contra tabulado INEGI."
    )
    parser.add_argument(
        "source",
        type=Path,
        help="Carpeta que contiene ti25hog.dbf, ti25res.dbf y ti25usu2.dbf, o ZIP que los contiene.",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Opcional: guardar resultados en JSON.",
    )
    parser.add_argument(
        "--output-csv",
        type=Path,
        default=None,
        help="Opcional: guardar resultados en CSV.",
    )
    parser.add_argument(
        "--output-hogares-csv",
        type=Path,
        default=None,
        help=(
            "Opcional: guardar desglose de una fila por hogar con personas de 6+, "
            "equipos celulares y contribución al control oficial INEGI."
        ),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Termina con código 2 si el control oficial no coincide exactamente con el tabulado.",
    )
    args = parser.parse_args(argv)

    temp = None
    try:
        files, temp = localizar_archivos(args.source)
        control = calcular_control_oficial(files["ti25usu2.dbf"])
        proxy = calcular_proxy_hogar(files["ti25hog.dbf"], files["ti25res.dbf"])
        imprimir_resultados(control, proxy)

        validacion = {
            key: comparar(int(control[key]), ref)
            for key, ref in INEGI_REFERENCIA_2025.items()
        }
        result = {
            "referencia_inegi_2025": INEGI_REFERENCIA_2025,
            "control_oficial": control,
            "validacion_control": validacion,
            "proxy_hogar": proxy,
            "nota_metodologica": (
                "El proxy por hogar no identifica líneas/SIM ni propietarios. "
                "La coincidencia exacta con el tabulado se valida con P8_1, P8_3 y FAC_PER."
            ),
        }

        if args.output_json:
            args.output_json.parent.mkdir(parents=True, exist_ok=True)
            args.output_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"\nJSON guardado en: {args.output_json}")

        if args.output_csv:
            guardar_csv(args.output_csv, control, proxy)

        if args.output_hogares_csv:
            detalle = guardar_detalle_hogares_csv(
                args.output_hogares_csv,
                files["ti25hog.dbf"],
                files["ti25res.dbf"],
                files["ti25usu2.dbf"],
            )
            if detalle["suma_contribucion_inegi_usuarios"] != INEGI_REFERENCIA_2025["total"]:
                print(
                    "ADVERTENCIA: el desglose por hogar no reconcilió el total oficial. "
                    "Revise llaves UPM/VIV_SEL/HOGAR.",
                    file=sys.stderr,
                )

        ok = all(v["coincide"] for v in validacion.values())
        if args.strict and not ok:
            return 2
        return 0

    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        if temp is not None:
            temp.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
