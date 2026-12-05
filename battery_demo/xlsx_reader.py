"""Zero-dependency standard-library reader for OOXML (.xlsx) worksheets.

Extracts worksheet names and cell text while preserving exact 1-based Excel row
numbers so battery_demo.ingest can perform column mapping, unit conversion,
quality reports, and 10-row spot checks without external Excel libraries.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_REL_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
CELL_REF = re.compile(r"^([A-Z]+)(\d+)$")
EXCEL_EPOCH = datetime(1899, 12, 30, tzinfo=timezone.utc)
BUILTIN_DATE_FORMATS = set(range(14, 23)) | set(range(45, 48))


def _col_index(letters: str) -> int:
    index = 0
    for ch in letters:
        index = index * 26 + (ord(ch) - ord("A") + 1)
    return index - 1


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    items = []
    for si in root.findall(f"{{{NS_MAIN}}}si"):
        parts = [node.text or "" for node in si.iter(f"{{{NS_MAIN}}}t")]
        items.append("".join(parts))
    return items


def _date_style_indices(archive: zipfile.ZipFile) -> set[int]:
    if "xl/styles.xml" not in archive.namelist():
        return set()
    try:
        root = ET.fromstring(archive.read("xl/styles.xml"))
    except ET.ParseError:
        return set()
    custom_date_ids = set()
    num_fmts = root.find(f"{{{NS_MAIN}}}numFmts")
    if num_fmts is not None:
        for fmt in num_fmts.findall(f"{{{NS_MAIN}}}numFmt"):
            code = (fmt.attrib.get("formatCode") or "").lower()
            if any(token in code for token in ("yy", "mm", "dd", "hh:mm")):
                try:
                    custom_date_ids.add(int(fmt.attrib.get("numFmtId", "-1")))
                except ValueError:
                    pass
    date_styles = set()
    cell_xfs = root.find(f"{{{NS_MAIN}}}cellXfs")
    if cell_xfs is not None:
        for idx, xf in enumerate(cell_xfs.findall(f"{{{NS_MAIN}}}xf")):
            try:
                fmt_id = int(xf.attrib.get("numFmtId", "0"))
            except ValueError:
                fmt_id = 0
            if fmt_id in BUILTIN_DATE_FORMATS or fmt_id in custom_date_ids:
                date_styles.add(idx)
    return date_styles


def _sheets_map(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    if "xl/workbook.xml" not in archive.namelist():
        raise ValueError("缺少 xl/workbook.xml")
    wb = ET.fromstring(archive.read("xl/workbook.xml"))
    rels = {}
    if "xl/_rels/workbook.xml.rels" in archive.namelist():
        rel_root = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        for rel in rel_root.findall(f"{{{NS_REL_PKG}}}Relationship"):
            rels[rel.attrib.get("Id", "")] = rel.attrib.get("Target", "")
    sheets = []
    sheets_node = wb.find(f"{{{NS_MAIN}}}sheets")
    if sheets_node is None:
        return []
    for idx, sheet in enumerate(sheets_node.findall(f"{{{NS_MAIN}}}sheet"), start=1):
        name = sheet.attrib.get("name") or f"Sheet{idx}"
        rid = sheet.attrib.get(f"{{{NS_REL_OFFICE}}}id", "")
        target = rels.get(rid, f"worksheets/sheet{idx}.xml").lstrip("/")
        if not target.startswith("xl/"):
            target = "xl/" + target
        sheets.append((name, target))
    return sheets


def _excel_serial_to_iso(raw: str) -> str:
    try:
        value = float(raw)
    except ValueError:
        return raw
    if not (1 <= value <= 100000):
        return raw
    moment = EXCEL_EPOCH + timedelta(days=value)
    ms = (moment.microsecond + 500) // 1000
    moment = moment.replace(microsecond=0)
    if ms == 1000:
        moment += timedelta(seconds=1)
    else:
        moment = moment.replace(microsecond=ms * 1000)
    return moment.strftime("%Y-%m-%dT%H:%M:%S") + (f".{moment.microsecond // 1000:03d}" if moment.microsecond else "") + "Z"


def read_xlsx(path: str | Path, sheet: str | None = None) -> tuple[list[str], list[tuple[int, dict[str, str]]], str, list[str]]:
    """Return (headers, [(excel_row_num, row_dict), ...], selected_sheet, all_sheet_names)."""
    path = Path(path)
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as error:
        raise ValueError(f"无法读取 Excel (.xlsx) 文件：{error}") from None

    with archive:
        sheets = _sheets_map(archive)
        if not sheets:
            raise ValueError("Excel 工作簿中没有可用工作表")
        sheet_names = [name for name, _ in sheets]
        if sheet:
            selected = next(((n, t) for n, t in sheets if n == sheet), None)
            if selected is None:
                raise ValueError(f"Excel 中找不到工作表：{sheet}")
        else:
            selected = sheets[0]
        sheet_name, target = selected
        if target not in archive.namelist():
            raise ValueError(f"Excel 工作表路径缺失：{target}")
        shared = _shared_strings(archive)
        date_styles = _date_style_indices(archive)
        root = ET.fromstring(archive.read(target))
        sheet_data = root.find(f"{{{NS_MAIN}}}sheetData")
        if sheet_data is None:
            raise ValueError("Excel 工作表为空")

        raw_rows: list[tuple[int, dict[int, str]]] = []
        for row_el in sheet_data.findall(f"{{{NS_MAIN}}}row"):
            try:
                row_num = int(row_el.attrib.get("r", len(raw_rows) + 1))
            except ValueError:
                row_num = len(raw_rows) + 1
            cells: dict[int, str] = {}
            fallback_col = 0
            for cell in row_el.findall(f"{{{NS_MAIN}}}c"):
                ref = cell.attrib.get("r", "")
                match = CELL_REF.match(ref)
                col = _col_index(match.group(1)) if match else fallback_col
                fallback_col = col + 1
                ctype = cell.attrib.get("t", "")
                style_idx = int(cell.attrib["s"]) if cell.attrib.get("s", "").isdigit() else -1
                if ctype == "inlineStr":
                    text = "".join(t.text or "" for t in cell.iter(f"{{{NS_MAIN}}}t"))
                else:
                    v_node = cell.find(f"{{{NS_MAIN}}}v")
                    raw = "" if v_node is None or v_node.text is None else v_node.text
                    if ctype == "s":
                        idx = int(raw) if raw.isdigit() else -1
                        text = shared[idx] if 0 <= idx < len(shared) else ""
                    elif ctype == "b":
                        text = "TRUE" if raw == "1" else "FALSE"
                    elif ctype in ("str", "e"):
                        text = raw
                    elif raw and style_idx in date_styles:
                        text = _excel_serial_to_iso(raw)
                    else:
                        text = raw
                cells[col] = text
            if any(v.strip() for v in cells.values()):
                raw_rows.append((row_num, cells))

        if not raw_rows:
            raise ValueError("Excel 工作表没有表头行")
        _, header_cells = raw_rows[0]
        max_col = max(header_cells)
        headers = [header_cells.get(col, "").strip() for col in range(max_col + 1)]
        while headers and not headers[-1]:
            headers.pop()
        if not headers or not any(headers):
            raise ValueError("Excel 表头行为空")

        records = []
        for row_num, cells in raw_rows[1:]:
            row_dict = {headers[col]: cells.get(col, "") for col in range(len(headers)) if headers[col]}
            records.append((row_num, row_dict))
        return headers, records, sheet_name, sheet_names
