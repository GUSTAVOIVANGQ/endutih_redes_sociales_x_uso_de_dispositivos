#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Genera el CSV reducido de hogares ENDUTIH 2025 a partir del CSV detallado.

Entrada esperada:
    endutih2025_hogares_detalle.csv

Salida principal:
    endutih2025_hogares_reducido.csv

El CSV reducido conserva solamente:
    - id_hogar
    - personas_6_mas
    - celulares_hogar
    - tiene_celular
    - lineas_proxy
    - situacion_celulares_vs_personas
    - usuario_oficial_inegi
    - aporte_al_total_inegi

IMPORTANTE:
- "lineas_proxy" NO es una línea/SIM observada por INEGI.
  Es la aproximación explícita 1 equipo celular = 1 línea.
- "aporte_al_total_inegi" se obtiene de la contribución oficial construida
  con EDAD >= 6, P8_1=1, P8_3=1 y FAC_PER.
- La suma esperada de aporte_al_total_inegi para ENDUTIH 2025 es 103,188,120.

Ejemplo:
    python generar_endutih2025_hogares_reducido.py \
        resultados/endutih2025_hogares_detalle.csv \
        --output resultados/endutih2025_hogares_reducido.csv \
        --summary resultados/endutih2025_resumen_simple.csv \
        --strict
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence


INEGI_TOTAL_USUARIOS_2025 = 103_188_120

COLUMNAS_REQUERIDAS = {
    "id_hogar",
    "personas_6_mas_muestra_hogar",
    "numero_equipos_celulares_hogar_P4_1_6_1",
    "dispone_celular_hogar_P4_1_6",
    "numero_lineas_proxy_1_equipo_1_linea",
    "clasificacion_equipos_vs_personas_6_mas",
    "usuario_oficial_muestra_P8_1_P8_3",
    "contribucion_inegi_usuarios_FAC_PER",
    "equipos_celulares_expandidos",
    "proxy_personas_con_celular_expandidas",
    "mas_equipos_que_personas_6_mas",
}


def as_int(value: object, default: int = 0) -> int:
    text = "" if value is None else str(value).strip()
    if text == "":
        return default
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return default


def si_no(value: object) -> str:
    return "Sí" if str(value).strip() == "1" else "No"


def clasificacion_simple(value: object) -> str:
    mapa = {
        "igual_equipos_y_personas_6_mas": "Igual celulares y personas 6+",
        "menos_equipos_que_personas_6_mas": "Menos celulares que personas 6+",
        "mas_equipos_que_personas_6_mas": "Más celulares que personas 6+",
        "sin_celular": "Sin celular",
    }
    text = "" if value is None else str(value).strip()
    return mapa.get(text, text)


def leer_detalle(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"No existe el archivo de entrada: {path}")

    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            raise ValueError("El CSV de entrada no contiene encabezados.")

        faltantes = sorted(COLUMNAS_REQUERIDAS - set(reader.fieldnames))
        if faltantes:
            raise ValueError(
                "El CSV no tiene las columnas requeridas: " + ", ".join(faltantes)
            )

        return list(reader)


def guardar_reducido(path: Path, rows: Iterable[Mapping[str, str]]) -> Dict[str, int]:
    columnas = [
        "id_hogar",
        "personas_6_mas",
        "celulares_hogar",
        "tiene_celular",
        "lineas_proxy",
        "situacion_celulares_vs_personas",
        "usuario_oficial_inegi",
        "aporte_al_total_inegi",
    ]

    path.parent.mkdir(parents=True, exist_ok=True)

    filas = 0
    total_inegi = 0
    hogares_con_celular = 0
    hogares_sin_celular = 0
    hogares_mas_cel_que_personas = 0
    equipos_expandidos = 0
    proxy_personas = 0

    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columnas)
        writer.writeheader()

        for r in rows:
            ncel = as_int(r["numero_equipos_celulares_hogar_P4_1_6_1"])
            aporte = as_int(r["contribucion_inegi_usuarios_FAC_PER"])
            tiene = str(r["dispone_celular_hogar_P4_1_6"]).strip() == "1"

            writer.writerow(
                {
                    "id_hogar": r["id_hogar"],
                    "personas_6_mas": as_int(r["personas_6_mas_muestra_hogar"]),
                    "celulares_hogar": ncel,
                    "tiene_celular": "Sí" if tiene else "No",
                    "lineas_proxy": as_int(
                        r["numero_lineas_proxy_1_equipo_1_linea"], ncel
                    ),
                    "situacion_celulares_vs_personas": clasificacion_simple(
                        r["clasificacion_equipos_vs_personas_6_mas"]
                    ),
                    "usuario_oficial_inegi": si_no(
                        r["usuario_oficial_muestra_P8_1_P8_3"]
                    ),
                    "aporte_al_total_inegi": aporte,
                }
            )

            filas += 1
            total_inegi += aporte
            equipos_expandidos += as_int(r["equipos_celulares_expandidos"])
            proxy_personas += as_int(r["proxy_personas_con_celular_expandidas"])

            if tiene:
                hogares_con_celular += 1
            else:
                hogares_sin_celular += 1

            if str(r["mas_equipos_que_personas_6_mas"]).strip() == "1":
                hogares_mas_cel_que_personas += 1

    return {
        "filas_hogares": filas,
        "total_inegi": total_inegi,
        "equipos_expandidos": equipos_expandidos,
        "proxy_personas": proxy_personas,
        "hogares_con_celular": hogares_con_celular,
        "hogares_sin_celular": hogares_sin_celular,
        "hogares_mas_cel_que_personas": hogares_mas_cel_que_personas,
    }


def guardar_resumen(path: Path, stats: Mapping[str, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    filas = [
        (
            "Total oficial INEGI de personas usuarias",
            stats["total_inegi"],
            "Debe coincidir exactamente con el tabulado",
        ),
        (
            "Celulares disponibles expandidos",
            stats["equipos_expandidos"],
            "Equipos, no personas ni SIM",
        ),
        (
            "Proxy personas con celular",
            stats["proxy_personas"],
            "min(personas 6+, celulares)",
        ),
        (
            "Hogares de la muestra con celular",
            stats["hogares_con_celular"],
            "Registros de hogar",
        ),
        (
            "Hogares de la muestra sin celular",
            stats["hogares_sin_celular"],
            "Registros de hogar",
        ),
        (
            "Hogares con más celulares que personas 6+",
            stats["hogares_mas_cel_que_personas"],
            "Posible señal de múltiples equipos",
        ),
    ]

    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["metrica", "valor", "interpretacion"])
        writer.writerows(filas)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Reduce el CSV detallado de hogares ENDUTIH 2025 y verifica "
            "el total oficial de usuarios de telefonía celular."
        )
    )
    parser.add_argument(
        "input_csv",
        type=Path,
        help="CSV detallado generado por endutih2025_celulares_detalle_hogares.py",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("endutih2025_hogares_reducido.csv"),
        help="Ruta del CSV reducido.",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=None,
        help="Opcional: genera también el CSV de resumen simple.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Devuelve código 2 si la suma de aporte_al_total_inegi "
            "no es exactamente 103,188,120."
        ),
    )

    args = parser.parse_args(argv)

    try:
        rows = leer_detalle(args.input_csv)
        stats = guardar_reducido(args.output, rows)

        if args.summary is not None:
            guardar_resumen(args.summary, stats)

        total = stats["total_inegi"]
        coincide = total == INEGI_TOTAL_USUARIOS_2025

        print("\n=== ENDUTIH 2025 | CSV REDUCIDO POR HOGAR ===")
        print(f"Hogares exportados            : {stats['filas_hogares']:,}")
        print(f"CSV reducido                  : {args.output}")
        if args.summary is not None:
            print(f"CSV resumen                   : {args.summary}")
        print(
            "Suma aporte oficial INEGI     : "
            f"{total:,} | referencia {INEGI_TOTAL_USUARIOS_2025:,} | "
            f"{'OK' if coincide else 'NO COINCIDE'}"
        )
        print(
            "Nota: lineas_proxy = aproximación 1 equipo celular = 1 línea; "
            "no es una variable SIM/propiedad observada."
        )

        if args.strict and not coincide:
            return 2
        return 0

    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
