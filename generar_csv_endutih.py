#!/usr/bin/env python3
"""
Genera resultados nacionales de ENDUTIH para:
  1) redes sociales por plataforma;
  2) dispositivos inteligentes (IoT).

Correcciones importantes frente a la versión anterior:
- La numeración de la pregunta de redes sociales CAMBIA por año.
- P7_16 no significa redes sociales en 2015-2022.
- El porcentaje por plataforma usa como denominador a las personas que
  declararon usar/acceder a redes sociales, no a toda la población de 6+.
- Para IoT, la fila "Sí usan" se calcula como la unión ponderada de las
  respuestas P9_1_1 ... P9_1_10. Los porcentajes de cada dispositivo se
  calculan sobre esa población usuaria de IoT, tal como el tabulado INEGI
  2025_u2ed901.xlsx, y no sobre toda la población de 6 años y más.
- El programa puede leer directamente el tabulado 2025_u2ed901.xlsx (sin
  openpyxl) y validar población total, "Sí usan" y las diez opciones IoT.
- Los DBF se leen por streaming y solo se extraen las columnas necesarias;
  no se cargan archivos de cientos de MB completos en memoria.
- Se genera un CSV de validación contra los totales publicados por INEGI.

Uso:
  python generar_csv_endutih_corregido.py
  python generar_csv_endutih_corregido.py --data-dir microdatos
  python generar_csv_endutih_corregido.py --referencia referencia_inegi_2025_unal562.csv

Salidas predeterminadas:
  endutih_redes_sociales_iot_corregido.csv
  validacion_endutih_inegi.csv
"""

from __future__ import annotations

import argparse
import csv
import math
import struct
import sys
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence


# ---------------------------------------------------------------------------
# Catálogos por periodo. Las opciones no fueron constantes en toda la serie.
# ---------------------------------------------------------------------------

REDES_2017_2018 = {
    "1": "Facebook",
    "2": "Twitter",
    "3": "Instagram",
    "4": "LinkedIn",
    "5": "Snapchat",
    "6": "Otras redes",
}

REDES_2019_2022 = {
    "1": "Facebook",
    "2": "Twitter",
    "3": "Instagram",
    "4": "LinkedIn",
    "5": "Snapchat",
    "6": "WhatsApp",
    "7": "YouTube",
    "8": "Pinterest",
    "9": "Messenger",
    "10": "Tumblr",
    "11": "Otras redes",
}

REDES_2023_2025 = {
    "1": "Facebook",
    "2": "X (Twitter)",
    "3": "Instagram",
    "4": "LinkedIn",
    "5": "Snapchat",
    "6": "WhatsApp",
    "7": "YouTube",
    "8": "Pinterest",
    "9": "Messenger",
    "10": "TikTok",
    "11": "Otras redes",
}

IOT_2023_2025 = {
    # Etiquetas del tabulado INEGI 2025_u2ed901.xlsx.
    "1": "Bocina o asistente del hogar",
    "2": "Sistemas de video vigilancia",
    "3": "Puertas o ventanas con cerrado digital",
    "4": "Termostato o dispositivos de ahorro de energía eléctrica",
    "5": "Luces o interruptores",
    "6": "Conexión eléctrica",
    "7": "Electrodomésticos",
    "8": "Dispositivos de entretenimiento",
    "9": "Automóvil o camioneta",
    "10": "Otros",
}


@dataclass(frozen=True)
class YearConfig:
    year: int
    # Variable que reproduce el total publicado "Para acceder a redes sociales".
    social_base_var: str
    # Prefijo de las variables binarias por plataforma. None = no existe desglose.
    social_prefix: str | None
    social_options: Mapping[str, str]
    social_question_code: str = ""
    # IoT solo existe desde 2023 y está en usuarios2.
    iot_prefix: str | None = None
    iot_options: Mapping[str, str] | None = None


YEAR_CONFIG: dict[int, YearConfig] = {
    # En 2015-2016 el tabulado publica acceso a redes sociales, pero el
    # cuestionario no ofrece el desglose comparable por plataforma.
    2015: YearConfig(2015, "P7_8_17", None, {}, "No comparable"),
    2016: YearConfig(2016, "P7_8_17", None, {}, "No comparable"),
    2017: YearConfig(2017, "P7_12", "P7_13_", REDES_2017_2018, "7.13"),
    2018: YearConfig(2018, "P7_13", "P7_14_", REDES_2017_2018, "7.14"),
    2019: YearConfig(2019, "P7_13", "P7_14_", REDES_2019_2022, "7.14"),
    2020: YearConfig(2020, "P7_13", "P7_14_", REDES_2019_2022, "7.14"),
    2021: YearConfig(2021, "P7_13", "P7_14_", REDES_2019_2022, "7.14"),
    2022: YearConfig(2022, "P7_13", "P7_14_", REDES_2019_2022, "7.14"),
    2023: YearConfig(
        2023, "P7_15", "P7_16_", REDES_2023_2025, "7.16",
        "P9_1_", IOT_2023_2025,
    ),
    2024: YearConfig(
        2024, "P7_15", "P7_16_", REDES_2023_2025, "7.16",
        "P9_1_", IOT_2023_2025,
    ),
    2025: YearConfig(
        2025, "P7_15", "P7_16_", REDES_2023_2025, "7.16",
        "P9_1_", IOT_2023_2025,
    ),
}


# ---------------------------------------------------------------------------
# Lector DBF por streaming
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DBFField:
    name: str
    field_type: str
    length: int
    decimals: int
    position: int  # posición dentro del registro, después del flag de borrado


def read_dbf_header(stream) -> tuple[int, int, list[DBFField]]:
    """Lee el encabezado DBF y deja el stream al inicio del primer registro."""
    header = stream.read(32)
    if len(header) != 32:
        raise ValueError("Encabezado DBF incompleto")

    num_records = struct.unpack_from("<I", header, 4)[0]
    header_size = struct.unpack_from("<H", header, 8)[0]
    record_size = struct.unpack_from("<H", header, 10)[0]

    descriptors = stream.read(header_size - 32)
    fields: list[DBFField] = []
    offset = 0
    position = 1  # primer byte del registro = flag de borrado

    while offset + 32 <= len(descriptors):
        raw = descriptors[offset : offset + 32]
        if raw[0] == 0x0D:
            break
        name = raw[0:11].rstrip(b"\x00").decode("latin-1")
        field_type = chr(raw[11])
        length = raw[16]
        decimals = raw[17]
        fields.append(DBFField(name, field_type, length, decimals, position))
        position += length
        offset += 32

    return num_records, record_size, fields


def parse_weight(raw: bytes) -> int:
    text = raw.decode("latin-1", errors="replace").strip()
    if not text:
        return 0
    try:
        return int(float(text))
    except ValueError:
        return 0


def weighted_yes_from_dbf(
    zip_path: Path,
    member: str,
    requested_fields: Iterable[str],
    factor_field: str = "FAC_PER",
    any_yes_fields: Iterable[str] = (),
) -> tuple[dict[str, int], int, set[str], int]:
    """Suma FAC_PER para valor ``1`` en las variables solicitadas.

    ``any_yes_fields`` permite calcular la unión ponderada: cada persona se
    cuenta una sola vez cuando al menos una de esas variables vale ``1``.

    Devuelve:
      (sumas_ponderadas_si, población_total_ponderada, campos_presentes,
       suma_ponderada_union)
    """
    requested_names = list(dict.fromkeys(requested_fields))
    requested = set(requested_names)
    requested.add(factor_field)
    any_upper = {name.upper() for name in any_yes_fields}

    with zipfile.ZipFile(zip_path) as zf, zf.open(member) as stream:
        num_records, record_size, fields = read_dbf_header(stream)
        by_name = {field.name.upper(): field for field in fields}
        present = {name for name in requested if name.upper() in by_name}

        if factor_field.upper() not in by_name:
            raise KeyError(f"No existe {factor_field} en {member}")

        factor = by_name[factor_field.upper()]
        selected = [by_name[name.upper()] for name in requested if name.upper() in by_name]
        sums = {field.name: 0 for field in selected if field.name.upper() != factor_field.upper()}
        total_weight = 0
        any_yes_weight = 0

        for _ in range(num_records):
            record = stream.read(record_size)
            if len(record) < record_size:
                break
            if record[0] == 0x2A:  # borrado
                continue

            weight = parse_weight(record[factor.position : factor.position + factor.length])
            total_weight += weight
            record_has_any = False

            for field in selected:
                if field.name.upper() == factor_field.upper():
                    continue
                value = record[field.position : field.position + field.length].decode(
                    "latin-1", errors="replace"
                ).strip()
                if value == "1":
                    sums[field.name] += weight
                    if field.name.upper() in any_upper:
                        record_has_any = True

            if record_has_any:
                any_yes_weight += weight

    # Normalizar llaves a los nombres solicitados, respetando mayúsculas del config.
    normalized: dict[str, int] = {}
    for requested_name in requested_names:
        real = by_name.get(requested_name.upper())
        if real is not None:
            normalized[requested_name] = sums.get(real.name, 0)

    return normalized, total_weight, {name.upper() for name in present}, any_yes_weight


# ---------------------------------------------------------------------------
# Detección flexible de ZIP y miembros DBF
# ---------------------------------------------------------------------------


def find_zip_for_year(data_dir: Path, year: int) -> Path | None:
    candidates = sorted(
        p for p in data_dir.glob("*.zip")
        if str(year) in p.name and "dbf" in p.name.lower()
    )
    if not candidates:
        return None

    # Preferir nombres sin sufijos de copia como "(1)".
    candidates.sort(key=lambda p: ("(" in p.name, len(p.name), p.name.lower()))
    return candidates[0]


def find_dbf_member(zip_path: Path, role: str) -> str | None:
    """Encuentra el DBF de usuarios o usuarios2 sin depender de la carpeta interna."""
    with zipfile.ZipFile(zip_path) as zf:
        members = [name for name in zf.namelist() if name.lower().endswith(".dbf")]

    def base(name: str) -> str:
        return Path(name).name.lower()

    if role == "usuarios2":
        matches = [
            name for name in members
            if "usuarios2" in base(name) or "usu2" in base(name)
        ]
    elif role == "usuarios":
        matches = [
            name for name in members
            if ("usuarios" in base(name) or "usu" in base(name))
            and "usuarios2" not in base(name)
            and "usu2" not in base(name)
        ]
    else:
        raise ValueError(f"Rol DBF no soportado: {role}")

    # Evitar residentes, hogares, viviendas por coincidencias accidentales.
    matches = [
        name for name in matches
        if not any(token in base(name) for token in ("residente", "hogar", "vivienda"))
    ]
    return sorted(matches, key=lambda x: (len(x), x.lower()))[0] if matches else None


# ---------------------------------------------------------------------------
# Cálculo y validación
# ---------------------------------------------------------------------------

OUTPUT_FIELDS = [
    "anio",
    "seccion",
    "pregunta_codigo",
    "pregunta_texto",
    "opcion_codigo",
    "opcion",
    "personas_estimadas",
    "porcentaje",
    "base_estimada",
    "universo",
    "variable_base",
    "variable_opcion",
    "estado",
    "nota",
]


def percent(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return ""
    return f"{100.0 * numerator / denominator:.2f}"


def load_reference(path: Path | None) -> dict[int, dict[str, int]]:
    if path is None or not path.exists():
        return {}
    result: dict[int, dict[str, int]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            year = int(row["anio"])
            result[year] = {
                "usuarios_internet": int(row["usuarios_internet"]),
                "acceso_redes_sociales": int(row["acceso_redes_sociales"]),
            }
    return result



def _xlsx_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    try:
        root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    except KeyError:
        return []
    ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    result: list[str] = []
    for item in root.findall("x:si", ns):
        result.append("".join(node.text or "" for node in item.iter() if node.tag.endswith("}t")))
    return result


def _xlsx_first_sheet_cells(path: Path, preferred_sheet: str | None = None) -> dict[str, object]:
    """Lee valores de una hoja XLSX usando únicamente la biblioteca estándar."""
    with zipfile.ZipFile(path) as zf:
        shared = _xlsx_shared_strings(zf)
        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        rel_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))

        main_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        pkg_rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"

        rel_targets = {
            rel.attrib["Id"]: rel.attrib["Target"]
            for rel in rel_root.findall(f"{{{pkg_rel_ns}}}Relationship")
        }
        sheets = wb_root.find(f"{{{main_ns}}}sheets")
        if sheets is None:
            raise ValueError(f"{path.name} no contiene hojas")

        chosen = None
        for sheet in sheets:
            if preferred_sheet and sheet.attrib.get("name") == preferred_sheet:
                chosen = sheet
                break
            if chosen is None:
                chosen = sheet
        if chosen is None:
            raise ValueError(f"{path.name} no contiene una hoja legible")

        rel_id = chosen.attrib[f"{{{rel_ns}}}id"]
        target = rel_targets[rel_id].replace("\\", "/")
        if target.startswith("/"):
            sheet_path = target.lstrip("/")
        elif target.startswith("xl/"):
            sheet_path = target
        else:
            sheet_path = "xl/" + target

        root = ET.fromstring(zf.read(sheet_path))
        values: dict[str, object] = {}
        for cell in root.iter(f"{{{main_ns}}}c"):
            ref = cell.attrib.get("r")
            if not ref:
                continue
            cell_type = cell.attrib.get("t")
            if cell_type == "inlineStr":
                value = "".join(
                    node.text or "" for node in cell.iter() if node.tag.endswith("}t")
                )
            else:
                value_node = cell.find(f"{{{main_ns}}}v")
                if value_node is None or value_node.text is None:
                    value = ""
                elif cell_type == "s":
                    idx = int(value_node.text)
                    value = shared[idx] if 0 <= idx < len(shared) else ""
                elif cell_type in ("str", "e"):
                    value = value_node.text
                else:
                    try:
                        number = float(value_node.text)
                        value = int(number) if number.is_integer() else number
                    except ValueError:
                        value = value_node.text
            values[ref] = value
        return values


def load_iot_reference_xlsx(path: Path | None) -> dict[int, dict[str, int]]:
    """Extrae la fila nacional del tabulado INEGI 2025_u2ed901.xlsx."""
    if path is None or not path.exists():
        return {}

    cells = _xlsx_first_sheet_cells(path, preferred_sheet="2025_u2ed901")
    national_row = None
    for ref, value in cells.items():
        if ref.startswith("A") and str(value).strip() == "Estados Unidos Mexicanos":
            national_row = "".join(ch for ch in ref if ch.isdigit())
            break
    if national_row is None:
        raise ValueError(
            f"No se encontró la fila 'Estados Unidos Mexicanos' en {path.name}"
        )

    columns = {
        "iot_total": "C",
        "iot_si_usan": "E",
        "iot_1": "G",
        "iot_2": "I",
        "iot_3": "K",
        "iot_4": "M",
        "iot_5": "O",
        "iot_6": "Q",
        "iot_7": "S",
        "iot_8": "U",
        "iot_9": "W",
        "iot_10": "Y",
    }
    extracted: dict[str, int] = {}
    for key, col in columns.items():
        raw = cells.get(f"{col}{national_row}")
        if not isinstance(raw, (int, float)):
            raise ValueError(f"Valor no numérico en {col}{national_row} de {path.name}: {raw!r}")
        extracted[key] = int(round(float(raw)))

    # El año se obtiene del título; si no aparece, se conserva 2025 porque es
    # el identificador oficial del tabulado entregado.
    title = str(cells.get("A1", ""))
    year = 2025
    for token in title.replace(",", " ").split():
        if token.isdigit() and len(token) == 4:
            year = int(token)
    return {year: extracted}


def validation_row(
    year: int,
    metric: str,
    variable: str,
    calculated: int | None,
    official: int | None,
    source_zip: str,
    status_override: str | None = None,
) -> dict[str, object]:
    if status_override:
        status = status_override
        difference = ""
        relative = ""
    elif calculated is None or official is None:
        status = "sin_referencia"
        difference = ""
        relative = ""
    else:
        diff = calculated - official
        difference = diff
        relative = f"{100.0 * diff / official:.6f}" if official else ""
        status = "COINCIDE" if abs(diff) <= 1 else "REVISAR"

    return {
        "anio": year,
        "indicador": metric,
        "variable_microdatos": variable,
        "calculado_microdatos": "" if calculated is None else calculated,
        "publicado_inegi": "" if official is None else official,
        "diferencia": difference,
        "diferencia_pct": relative,
        "estado": status,
        "archivo_zip": source_zip,
    }


def process_year(
    data_dir: Path,
    cfg: YearConfig,
    reference: Mapping[int, Mapping[str, int]],
    iot_reference: Mapping[int, Mapping[str, int]],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    rows: list[dict[str, object]] = []
    validation: list[dict[str, object]] = []

    zip_path = find_zip_for_year(data_dir, cfg.year)
    official = reference.get(cfg.year, {})
    if zip_path is None:
        for metric, var, key in (
            ("Personas usuarias de internet", "P7_1", "usuarios_internet"),
            ("Personas que acceden/usan redes sociales", cfg.social_base_var, "acceso_redes_sociales"),
        ):
            validation.append(validation_row(
                cfg.year, metric, var, None, official.get(key), "", "zip_faltante"
            ))
        return rows, validation

    users_member = find_dbf_member(zip_path, "usuarios")
    if users_member is None:
        raise FileNotFoundError(f"No se encontró DBF de usuarios en {zip_path.name}")

    requested = {"P7_1", cfg.social_base_var}
    if cfg.social_prefix:
        requested.update(f"{cfg.social_prefix}{code}" for code in cfg.social_options)

    social_sums, population, present, _ = weighted_yes_from_dbf(
        zip_path, users_member, requested
    )
    internet_total = social_sums.get("P7_1")
    social_base = social_sums.get(cfg.social_base_var)

    validation.append(validation_row(
        cfg.year,
        "Personas usuarias de internet",
        "P7_1",
        internet_total,
        official.get("usuarios_internet"),
        zip_path.name,
    ))
    validation.append(validation_row(
        cfg.year,
        "Personas que acceden/usan redes sociales",
        cfg.social_base_var,
        social_base,
        official.get("acceso_redes_sociales"),
        zip_path.name,
    ))

    if cfg.social_prefix is None:
        rows.append({
            "anio": cfg.year,
            "seccion": "VII",
            "pregunta_codigo": "No comparable",
            "pregunta_texto": "¿Qué redes sociales utiliza?",
            "opcion_codigo": "",
            "opcion": "Sin desglose comparable por plataforma",
            "personas_estimadas": "",
            "porcentaje": "",
            "base_estimada": "" if social_base is None else social_base,
            "universo": "Personas que acceden a redes sociales",
            "variable_base": cfg.social_base_var,
            "variable_opcion": "",
            "estado": "no_disponible",
            "nota": "El levantamiento permite validar el total de acceso a redes sociales, pero no el desglose comparable por plataforma.",
        })
    else:
        if social_base is None:
            raise KeyError(
                f"Falta variable base {cfg.social_base_var} en {users_member}"
            )
        for code, label in cfg.social_options.items():
            variable = f"{cfg.social_prefix}{code}"
            if variable.upper() not in present:
                rows.append({
                    "anio": cfg.year,
                    "seccion": "VII",
                    "pregunta_codigo": cfg.social_question_code,
                    "pregunta_texto": "¿Qué redes sociales utiliza?",
                    "opcion_codigo": code,
                    "opcion": label,
                    "personas_estimadas": "",
                    "porcentaje": "",
                    "base_estimada": social_base,
                    "universo": "Personas que declararon usar redes sociales",
                    "variable_base": cfg.social_base_var,
                    "variable_opcion": variable,
                    "estado": "variable_faltante",
                    "nota": "La opción no está presente en este archivo/año.",
                })
                continue
            estimated = social_sums.get(variable, 0)
            rows.append({
                "anio": cfg.year,
                "seccion": "VII",
                "pregunta_codigo": cfg.social_question_code,
                "pregunta_texto": "¿Qué redes sociales utiliza?",
                "opcion_codigo": code,
                "opcion": label,
                "personas_estimadas": estimated,
                "porcentaje": percent(estimated, social_base),
                "base_estimada": social_base,
                "universo": "Personas que declararon usar redes sociales",
                "variable_base": cfg.social_base_var,
                "variable_opcion": variable,
                "estado": "ok",
                "nota": "Porcentaje calculado sobre la base de personas usuarias de redes sociales.",
            })

    # IoT: "Sí usan" es la unión de P9_1_1 ... P9_1_10.
    # Los porcentajes de los equipos se calculan sobre esa unión, tal como
    # aparece en el tabulado 2025_u2ed901.xlsx.
    if cfg.iot_prefix and cfg.iot_options:
        users2_member = find_dbf_member(zip_path, "usuarios2")
        union_label = f"ANY({cfg.iot_prefix}1:{cfg.iot_prefix}10)"
        official_iot = iot_reference.get(cfg.year, {})
        if users2_member is None:
            for code, label in [("0", "Sí usan al menos un dispositivo inteligente"), *cfg.iot_options.items()]:
                rows.append({
                    "anio": cfg.year,
                    "seccion": "IX",
                    "pregunta_codigo": "9.1",
                    "pregunta_texto": "Uso de dispositivos inteligentes (IoT)",
                    "opcion_codigo": code,
                    "opcion": label,
                    "personas_estimadas": "",
                    "porcentaje": "",
                    "base_estimada": "",
                    "universo": "Población de 6 años y más" if code == "0" else "Personas que usaron al menos un dispositivo inteligente",
                    "variable_base": "FAC_PER" if code == "0" else union_label,
                    "variable_opcion": union_label if code == "0" else f"{cfg.iot_prefix}{code}",
                    "estado": "archivo_usuarios2_faltante",
                    "nota": "No se localizó el DBF usuarios2 dentro del ZIP.",
                })
        else:
            iot_vars = [f"{cfg.iot_prefix}{code}" for code in cfg.iot_options]
            iot_sums, iot_population, iot_present, iot_users = weighted_yes_from_dbf(
                zip_path, users2_member, iot_vars, any_yes_fields=iot_vars
            )

            validation.append(validation_row(
                cfg.year,
                "Población de 6 años y más",
                "FAC_PER",
                iot_population,
                official_iot.get("iot_total"),
                zip_path.name,
            ))
            validation.append(validation_row(
                cfg.year,
                "Personas que usan al menos un dispositivo inteligente",
                union_label,
                iot_users,
                official_iot.get("iot_si_usan"),
                zip_path.name,
            ))

            rows.append({
                "anio": cfg.year,
                "seccion": "IX",
                "pregunta_codigo": "9.1",
                "pregunta_texto": "Uso de dispositivos inteligentes (IoT)",
                "opcion_codigo": "0",
                "opcion": "Sí usan al menos un dispositivo inteligente",
                "personas_estimadas": iot_users,
                "porcentaje": percent(iot_users, iot_population),
                "base_estimada": iot_population,
                "universo": "Población de 6 años y más",
                "variable_base": "FAC_PER",
                "variable_opcion": union_label,
                "estado": "ok",
                "nota": "Cada persona se cuenta una sola vez si al menos una variable P9_1_* vale 1.",
            })

            for code, label in cfg.iot_options.items():
                variable = f"{cfg.iot_prefix}{code}"
                is_present = variable.upper() in iot_present
                estimated = iot_sums.get(variable, 0) if is_present else None
                validation.append(validation_row(
                    cfg.year,
                    f"IoT: {label}",
                    variable,
                    estimated,
                    official_iot.get(f"iot_{code}"),
                    zip_path.name,
                    None if is_present else "variable_faltante",
                ))
                rows.append({
                    "anio": cfg.year,
                    "seccion": "IX",
                    "pregunta_codigo": "9.1",
                    "pregunta_texto": "Uso de dispositivos inteligentes (IoT)",
                    "opcion_codigo": code,
                    "opcion": label,
                    "personas_estimadas": "" if estimated is None else estimated,
                    "porcentaje": "" if estimated is None else percent(estimated, iot_users),
                    "base_estimada": iot_users,
                    "universo": "Personas que usaron al menos un dispositivo inteligente conectado a internet o a una red local",
                    "variable_base": union_label,
                    "variable_opcion": variable,
                    "estado": "ok" if is_present else "variable_faltante",
                    "nota": "Porcentaje calculado sobre la fila 'Sí usan' del tabulado INEGI." if is_present else "La variable no está presente.",
                })

    return rows, validation


def write_csv(path: Path, rows: Sequence[Mapping[str, object]], fields: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Procesa ENDUTIH por streaming y valida contra totales INEGI."
    )
    parser.add_argument("--data-dir", type=Path, default=Path("microdatos"))
    parser.add_argument(
        "--salida",
        type=Path,
        default=Path("endutih_redes_sociales_iot_corregido.csv"),
    )
    parser.add_argument(
        "--validacion",
        type=Path,
        default=Path("validacion_endutih_inegi.csv"),
    )
    parser.add_argument(
        "--referencia",
        type=Path,
        default=Path("referencia_inegi_2025_unal562.csv"),
        help="CSV con columnas anio, usuarios_internet, acceso_redes_sociales.",
    )
    parser.add_argument(
        "--tabulado-iot",
        type=Path,
        default=Path("2025_u2ed901.xlsx"),
        help="Tabulado INEGI de usuarios de dispositivos inteligentes; se usa para validar 2025.",
    )
    parser.add_argument(
        "--anios",
        nargs="*",
        type=int,
        default=sorted(YEAR_CONFIG),
        help="Años a procesar; por omisión 2015-2025.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    reference = load_reference(args.referencia)
    iot_reference = load_iot_reference_xlsx(args.tabulado_iot)
    all_rows: list[dict[str, object]] = []
    all_validation: list[dict[str, object]] = []

    for year in sorted(set(args.anios)):
        cfg = YEAR_CONFIG.get(year)
        if cfg is None:
            print(f"[omitido] No hay configuración para {year}", file=sys.stderr)
            continue
        print(f"Procesando {year}...")
        try:
            rows, validation = process_year(args.data_dir, cfg, reference, iot_reference)
            all_rows.extend(rows)
            all_validation.extend(validation)
            if rows:
                print(f"  OK: {len(rows)} filas de resultados")
            else:
                print("  Sin resultados: ZIP ausente o año no disponible")
        except Exception as exc:  # continuar con los demás años, pero registrar error
            print(f"  ERROR: {exc}", file=sys.stderr)
            all_validation.append(validation_row(
                year, "Error de procesamiento", "", None, None, "", f"ERROR: {exc}"
            ))

    def option_sort(value: object) -> tuple[int, str]:
        text = str(value)
        try:
            return (0, f"{int(text):04d}")
        except ValueError:
            return (1, text)

    all_rows.sort(key=lambda r: (
        int(r["anio"]), str(r["seccion"]), str(r["pregunta_codigo"]),
        option_sort(r["opcion_codigo"])
    ))
    all_validation.sort(key=lambda r: (int(r["anio"]), str(r["indicador"])))

    write_csv(args.salida, all_rows, OUTPUT_FIELDS)
    write_csv(
        args.validacion,
        all_validation,
        [
            "anio", "indicador", "variable_microdatos", "calculado_microdatos",
            "publicado_inegi", "diferencia", "diferencia_pct", "estado", "archivo_zip",
        ],
    )

    print(f"\nResultados: {args.salida.resolve()}")
    print(f"Validación: {args.validacion.resolve()}")
    if iot_reference:
        print(f"Tabulado IoT cargado: {args.tabulado_iot.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
