"""
Full Office Suite Automation Plugin for JARVIS Tactical Clean HUD.
100% original MIT-licensed clean-room code supporting:
  - Word (.docx): styled creation, headings, bullets, tables, append, read
  - Excel (.xlsx / .bas / optional .xlsm COM): styled tables, native formulas
    (=SUM, =AVERAGE, =IF, =VLOOKUP, etc.), charts, VBA macro modules, read
  - PowerPoint (.pptx): modern dark-executive presentations, read
  - PDF (.pdf): read/merge when pypdf or pdfplumber is available
Strictly portable (uses cfg.get_projects_dir('Office_Docs')) and respects Central Moderna permissions.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from jarvis_core import config as _jcfg
from jarvis_core import permissions as perms_mod
from jarvis_core import runtime_log as rlog

DOCS_DIR = _jcfg.get_projects_dir("Office_Docs")

PLUGIN = {
    "name": "office_automation",
    "tier": "core",
    "brief": "Pacote Office completo: Word (.docx), Excel (.xlsx com fórmulas, gráficos e macros VBA), PowerPoint (.pptx) e PDF.",
    "description": (
        "Cria, lê e edita documentos Word (.docx), planilhas Excel (.xlsx) com cabeçalhos "
        "estilizados, fórmulas nativas (=SOMA/=SUM, =MEDIA/=AVERAGE, etc.), gráficos de barras "
        "e módulos de macro VBA (.bas / .xlsm opcional via COM), apresentações PowerPoint (.pptx) "
        "e leitura/mesclagem de PDFs."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "create_docx, append_docx, read_docx, create_xlsx, add_excel_formula, "
                    "create_excel_macro, read_xlsx, create_pptx, add_pptx_image, read_pptx, read_pdf, merge_pdfs ou list_docs."
                ),
            },
            "file_path": {"type": "STRING", "description": "Nome ou caminho do arquivo."},
            "title": {"type": "STRING", "description": "Título do documento, aba Excel ou capa PowerPoint."},
            "content": {"type": "STRING", "description": "Conteúdo texto, CSV/JSON de linhas ou seções separadas por ---."},
            "image_path": {"type": "STRING", "description": "Caminho de imagem (.png/.jpg) para inserir em slide PowerPoint."},
            "formulas_json": {"type": "STRING", "description": "JSON de fórmulas Excel ex: {\"B6\":\"=SUM(B2:B5)\"}."},
            "slides_json": {"type": "STRING", "description": "JSON de slides [{\"title\":\"...\",\"bullets\":[\"...\"]}]."},
            "macro_name": {"type": "STRING", "description": "Nome da macro VBA (ex: AutoFormatarTabela)."},
            "vba_code": {"type": "STRING", "description": "Código VBA opcional ou template ('auto_format', 'sum_report')."},
            "add_chart": {"type": "BOOLEAN", "description": "True para inserir gráfico de barras no Excel."},
            "open_after": {"type": "BOOLEAN", "description": "True para abrir o arquivo criado na tela."},
        },
        "required": ["action"],
    },
}

_VBA_TEMPLATES: dict[str, str] = {
    "auto_format": (
        "Sub {name}()\n"
        "    ' Formata automaticamente a regiao de dados da planilha ativa\n"
        "    Dim rng As Range\n"
        "    Set rng = ActiveSheet.Range(\"A1\").CurrentRegion\n"
        "    If rng.Rows.Count < 1 Then Exit Sub\n"
        "    rng.Rows(1).Font.Bold = True\n"
        "    rng.Rows(1).Font.Color = RGB(255, 255, 255)\n"
        "    rng.Rows(1).Interior.Color = RGB(14, 34, 58)\n"
        "    rng.Columns.AutoFit\n"
        "    rng.Borders.LineStyle = xlContinuous\n"
        "End Sub\n"
    ),
    "sum_report": (
        "Sub {name}()\n"
        "    ' Adiciona linha de TOTAL usando formula SUM na ultima coluna numerica\n"
        "    Dim ws As Worksheet\n"
        "    Dim lastRow As Long, col As Long\n"
        "    Set ws = ActiveSheet\n"
        "    lastRow = ws.Cells(ws.Rows.Count, 1).End(xlUp).Row\n"
        "    If lastRow < 2 Then Exit Sub\n"
        "    ws.Cells(lastRow + 1, 1).Value = \"TOTAL\"\n"
        "    ws.Cells(lastRow + 1, 1).Font.Bold = True\n"
        "    For col = 2 To ws.UsedRange.Columns.Count\n"
        "        If IsNumeric(ws.Cells(2, col).Value) Then\n"
        "            ws.Cells(lastRow + 1, col).FormulaR1C1 = \"=SUM(R2C:R[-1]C)\"\n"
        "            ws.Cells(lastRow + 1, col).Font.Bold = True\n"
        "        End If\n"
        "    Next col\n"
        "    ws.Columns.AutoFit\n"
        "End Sub\n"
    ),
}

_WRITE_ACTIONS = {
    "create_docx",
    "append_docx",
    "create_xlsx",
    "add_excel_formula",
    "create_excel_macro",
    "create_pptx",
    "add_pptx_image",
    "merge_pdfs",
}


def _get_docs_dir() -> Path:
    d = DOCS_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve(raw: str | None, ext: str, default_stem: str = "documento_jarvis") -> Path:
    base = _get_docs_dir()
    if not raw or not str(raw).strip():
        return base / f"{default_stem}{ext}"
    p = Path(str(raw).strip().strip('"'))
    if not p.is_absolute():
        if p.suffix.lower() != ext:
            p = p.with_suffix(ext)
        p = base / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _maybe_open(fp: Path, open_after: bool) -> None:
    if open_after and os.name == "nt" and hasattr(os, "startfile") and fp.is_file():
        try:
            os.startfile(str(fp))  # type: ignore[attr-defined]
        except Exception:
            pass


def _parse_rows(raw_content: str) -> list[list[Any]]:
    txt = str(raw_content or "").strip()
    if not txt:
        return []
    try:
        parsed = json.loads(txt)
        if isinstance(parsed, list):
            return [r if isinstance(r, list) else [r] for r in parsed]
    except Exception:
        pass
    rows: list[list[Any]] = []
    for line in txt.splitlines():
        s = line.strip()
        if not s:
            continue
        sep = ";" if ";" in s else ","
        row: list[Any] = []
        for cell in s.split(sep):
            val = cell.strip()
            if val.startswith("="):
                row.append(val)
            else:
                try:
                    row.append(int(val))
                except ValueError:
                    try:
                        row.append(float(val.replace(",", ".")))
                    except ValueError:
                        row.append(val)
        rows.append(row)
    return rows


def _style_excel_sheet(ws: Any) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    if ws.max_row >= 1:
        fill = PatternFill(start_color="0E223A", end_color="0E223A", fill_type="solid")
        font = Font(bold=True, color="FFFFFF")
        for cell in ws[1]:
            cell.fill = fill
            cell.font = font
            cell.alignment = Alignment(horizontal="left", vertical="center")
    for col_idx in range(1, ws.max_column + 1):
        max_len = 10
        for row_idx in range(1, min(ws.max_row + 1, 60)):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(44, max_len + 4)


def run(parameters: dict[str, Any] | None = None, player: Any = None, session_memory: Any = None, **kwargs: Any) -> str:
    p = dict(parameters or {})
    p.update(kwargs)
    act = str(p.get("action") or "list_docs").strip().lower()
    open_after = bool(p.get("open_after", False))

    if not perms_mod.is_allowed("dia_a_dia"):
        return "A permissão 'Lembretes, notas, Office e som' está desativada na Central Moderna."
    if act in _WRITE_ACTIONS and not perms_mod.is_allowed("arquivos_write"):
        return "Gravação de arquivos bloqueada na Central Moderna (ajuste 'Nível de acesso a arquivos')."

    try:
        if act == "list_docs":
            ddir = _get_docs_dir()
            files = sorted(ddir.glob("*.*"), key=lambda x: x.stat().st_mtime, reverse=True)
            if not files:
                return f"Nenhum documento ainda em {ddir}."
            lines = [f"- {f.name} ({f.stat().st_size} B)" for f in files[:25]]
            return f"Documentos Office em {ddir} ({len(files)}):\n" + "\n".join(lines)

        if act in ("create_docx", "append_docx"):
            from docx import Document
            fp = _resolve(p.get("file_path"), ".docx", "relatorio_jarvis")
            doc = Document(str(fp)) if (act == "append_docx" and fp.is_file()) else Document()
            title = str(p.get("title") or "").strip()
            if title and act == "create_docx":
                doc.add_heading(title, level=1)
            content = str(p.get("content") or "").strip()
            for raw_line in content.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                if line.startswith("# "):
                    doc.add_heading(line[2:].strip(), level=1)
                elif line.startswith("## "):
                    doc.add_heading(line[3:].strip(), level=2)
                elif line.startswith(("- ", "* ")):
                    doc.add_paragraph(line[2:].strip(), style="List Bullet")
                else:
                    doc.add_paragraph(line)
            tables_raw = str(p.get("tables_json") or "").strip()
            if tables_raw:
                rows = json.loads(tables_raw)
                if isinstance(rows, list) and rows and isinstance(rows[0], list):
                    tbl = doc.add_table(rows=len(rows), cols=len(rows[0]))
                    tbl.style = "Table Grid"
                    for r_i, r_vals in enumerate(rows):
                        for c_i, val in enumerate(r_vals):
                            if c_i < len(tbl.columns):
                                tbl.cell(r_i, c_i).text = str(val)
            doc.save(str(fp))
            _maybe_open(fp, open_after)
            rlog.log_event("office", f"{act} -> {fp.name}")
            return f"Documento Word salvo em {fp} ({fp.stat().st_size} bytes)."

        if act == "read_docx":
            from docx import Document
            fp = _resolve(p.get("file_path"), ".docx")
            if not fp.is_file():
                return f"Arquivo Word não encontrado: {fp}"
            doc = Document(str(fp))
            text = "\n".join(par.text for par in doc.paragraphs if par.text.strip())
            return f"Conteúdo de {fp.name} ({len(text)} chars):\n{text[:1800]}"

        if act == "create_xlsx":
            import openpyxl
            from openpyxl.chart import BarChart, Reference
            fp = _resolve(p.get("file_path"), ".xlsx", "planilha_jarvis")
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = re.sub(r"[\[\]:*?/\\]", "", str(p.get("title") or "Dados"))[:30] or "Dados"
            rows = _parse_rows(str(p.get("content") or ""))
            for r in rows:
                ws.append(r)
            formulas_raw = str(p.get("formulas_json") or "").strip()
            applied_formulas = 0
            if formulas_raw:
                fmap = json.loads(formulas_raw)
                if isinstance(fmap, dict):
                    for cell_ref, formula in fmap.items():
                        fs = str(formula or "").strip()
                        if fs and not fs.startswith("="):
                            fs = "=" + fs
                        ws[str(cell_ref).strip().upper()] = fs
                        applied_formulas += 1
            _style_excel_sheet(ws)
            if bool(p.get("add_chart", False)) and ws.max_row >= 2 and ws.max_column >= 2:
                chart = BarChart()
                chart.title = str(p.get("title") or "Resumo")
                data_ref = Reference(ws, min_col=2, min_row=1, max_col=ws.max_column, max_row=ws.max_row)
                cats_ref = Reference(ws, min_col=1, min_row=2, max_row=ws.max_row)
                chart.add_data(data_ref, titles_from_data=True)
                chart.set_categories(cats_ref)
                ws.add_chart(chart, f"A{ws.max_row + 3}")
            wb.save(str(fp))
            _maybe_open(fp, open_after)
            rlog.log_event("office", f"create_xlsx -> {fp.name} rows={len(rows)} formulas={applied_formulas}")
            return (
                f"Planilha Excel criada em {fp} ({len(rows)} linhas"
                f"{', ' + str(applied_formulas) + ' fórmula(s)' if applied_formulas else ''}"
                f"{', com gráfico' if p.get('add_chart') else ''})."
            )

        if act == "add_excel_formula":
            import openpyxl
            fp = _resolve(p.get("file_path"), ".xlsx", "planilha_jarvis")
            if not fp.is_file():
                return f"Planilha Excel não encontrada: {fp}"
            wb = openpyxl.load_workbook(str(fp))
            ws = wb.active
            fmap: dict[str, str] = {}
            formulas_raw = str(p.get("formulas_json") or "").strip()
            if formulas_raw:
                parsed = json.loads(formulas_raw)
                if isinstance(parsed, dict):
                    fmap.update({str(k): str(v) for k, v in parsed.items()})
            if p.get("cell") and p.get("formula"):
                fmap[str(p["cell"])] = str(p["formula"])
            if not fmap:
                return "Informe 'formulas_json' (ex: {\"B6\":\"=SUM(B2:B5)\"}) ou 'cell' e 'formula'."
            for ref, fstr in fmap.items():
                fs = str(fstr).strip()
                if not fs.startswith("="):
                    fs = "=" + fs
                ws[ref.strip().upper()] = fs
            _style_excel_sheet(ws)
            wb.save(str(fp))
            _maybe_open(fp, open_after)
            return f"Fórmula(s) aplicada(s) em {fp.name}: {', '.join(f'{k}={v}' for k, v in fmap.items())}."

        if act == "create_excel_macro":
            import openpyxl
            mname = re.sub(r"[^A-Za-z0-9_]", "", str(p.get("macro_name") or "MacroJarvis")) or "MacroJarvis"
            raw_vba = str(p.get("vba_code") or "auto_format").strip()
            if raw_vba in _VBA_TEMPLATES:
                vba_code = _VBA_TEMPLATES[raw_vba].format(name=mname)
            elif "sub " not in raw_vba.lower():
                vba_code = f"Sub {mname}()\n    {raw_vba}\nEnd Sub\n"
            else:
                vba_code = raw_vba

            base_fp = _resolve(p.get("file_path"), ".xlsx", f"macro_{mname.lower()}")
            bas_fp = base_fp.with_suffix(".bas")
            bas_fp.write_text(vba_code, encoding="utf-8")

            if not base_fp.is_file():
                wb = openpyxl.Workbook()
                ws = wb.active
                ws.title = "Dados"
                rows = _parse_rows(str(p.get("content") or ""))
                for r in rows:
                    ws.append(r)
                _style_excel_sheet(ws)
                wb.save(str(base_fp))

            xlsm_note = ""
            if bool(p.get("try_com_xlsm", False)) and os.name == "nt":
                try:
                    import win32com.client  # type: ignore
                    xlsm_fp = base_fp.with_suffix(".xlsm")
                    excel = win32com.client.DispatchEx("Excel.Application")
                    excel.Visible = False
                    excel.DisplayAlerts = False
                    try:
                        com_wb = excel.Workbooks.Open(str(base_fp.resolve()))
                        mod = com_wb.VBProject.VBComponents.Add(1)
                        mod.Name = mname
                        mod.CodeModule.AddFromString(vba_code)
                        com_wb.SaveAs(str(xlsm_fp.resolve()), FileFormat=52)
                        com_wb.Close(False)
                        xlsm_note = f" Também gerei {xlsm_fp.name} (.xlsm) com a macro embutida!"
                    finally:
                        excel.Quit()
                except Exception as exc:
                    xlsm_note = f" (COM .xlsm indisponível — importe {bas_fp.name} via Alt+F11 no Excel: {type(exc).__name__})."
            _maybe_open(base_fp, open_after)
            rlog.log_event("office", f"create_excel_macro -> {bas_fp.name}")
            return (
                f"Macro VBA '{mname}' salva em {bas_fp} e planilha base em {base_fp}.{xlsm_note} "
                "Para importar manualmente: abra o Excel, pressione Alt+F11 > Arquivo > Importar Arquivo."
            )

        if act == "read_xlsx":
            import openpyxl
            fp = _resolve(p.get("file_path"), ".xlsx")
            if not fp.is_file():
                return f"Planilha Excel não encontrada: {fp}"
            wb = openpyxl.load_workbook(str(fp), data_only=False)
            ws = wb.active
            preview = []
            for idx, row in enumerate(ws.iter_rows(values_only=True), 1):
                if idx > 30:
                    break
                preview.append(" | ".join("" if v is None else str(v) for v in row))
            return f"Planilha {fp.name} (aba '{ws.title}', {ws.max_row}x{ws.max_column}):\n" + "\n".join(preview)

        if act == "create_pptx":
            from pptx import Presentation
            from pptx.dml.color import RGBColor
            from pptx.util import Pt

            fp = _resolve(p.get("file_path"), ".pptx", "apresentacao_jarvis")
            prs = Presentation()
            title_txt = str(p.get("title") or "Apresentação JARVIS").strip()

            def _dark_bg(slide: Any) -> None:
                fill = slide.background.fill
                fill.solid()
                fill.fore_color.rgb = RGBColor(10, 18, 32)

            # Title slide
            s0 = prs.slides.add_slide(prs.slide_layouts[0])
            _dark_bg(s0)
            s0.shapes.title.text = title_txt
            for run in s0.shapes.title.text_frame.paragraphs[0].runs:
                run.font.color.rgb = RGBColor(0, 229, 255)
                run.font.bold = True
            if len(s0.placeholders) > 1:
                s0.placeholders[1].text = "Gerado pelo JARVIS Tactical Clean HUD"
                for run in s0.placeholders[1].text_frame.paragraphs[0].runs:
                    run.font.color.rgb = RGBColor(200, 220, 240)

            slides_data: list[dict[str, Any]] = []
            slides_raw = str(p.get("slides_json") or "").strip()
            if slides_raw:
                parsed_s = json.loads(slides_raw)
                if isinstance(parsed_s, list):
                    slides_data = [x for x in parsed_s if isinstance(x, dict)]
            if not slides_data:
                content = str(p.get("content") or "").strip()
                sections = [sec.strip() for sec in content.split("---") if sec.strip()] if content else []
                for idx, sec in enumerate(sections, start=1):
                    lines = [ln.strip(" -*") for ln in sec.splitlines() if ln.strip()]
                    if lines:
                        slides_data.append({"title": lines[0], "bullets": lines[1:] or [lines[0]]})
            if not slides_data:
                slides_data.append({"title": "Visão Geral", "bullets": ["Tópico 1", "Tópico 2", "Próximos passos"]})

            for sd in slides_data[:20]:
                sl = prs.slides.add_slide(prs.slide_layouts[1])
                _dark_bg(sl)
                sl.shapes.title.text = str(sd.get("title") or "Slide")
                for run in sl.shapes.title.text_frame.paragraphs[0].runs:
                    run.font.color.rgb = RGBColor(0, 255, 136)
                    run.font.bold = True
                tf = sl.placeholders[1].text_frame
                tf.clear()
                bullets = sd.get("bullets") or []
                for b_i, btxt in enumerate(bullets):
                    par = tf.paragraphs[0] if b_i == 0 else tf.add_paragraph()
                    par.text = str(btxt)
                    par.font.size = Pt(18)
                    par.font.color.rgb = RGBColor(236, 246, 255)

            img_raw = str(p.get("image_path") or "").strip().strip('"')
            if img_raw:
                from pptx.util import Inches
                img_fp = Path(img_raw).expanduser()
                if img_fp.is_file():
                    sl_img = prs.slides.add_slide(prs.slide_layouts[5])
                    _dark_bg(sl_img)
                    if sl_img.shapes.title:
                        sl_img.shapes.title.text = str(p.get("image_title") or title_txt)
                        for run in sl_img.shapes.title.text_frame.paragraphs[0].runs:
                            run.font.color.rgb = RGBColor(0, 255, 136)
                            run.font.bold = True
                    sl_img.shapes.add_picture(str(img_fp), Inches(1.2), Inches(1.6), width=Inches(7.5))

            prs.save(str(fp))
            _maybe_open(fp, open_after)
            rlog.log_event("office", f"create_pptx -> {fp.name} slides={len(prs.slides)}")
            return f"Apresentação PowerPoint criada em {fp} ({len(prs.slides)} slide(s))."

        if act == "add_pptx_image":
            from pptx import Presentation
            from pptx.dml.color import RGBColor
            from pptx.util import Inches

            fp = _resolve(p.get("file_path"), ".pptx", "apresentacao_jarvis")
            img_raw = str(p.get("image_path") or "").strip().strip('"')
            if not img_raw:
                return "Informe 'image_path' com o caminho da imagem (.png/.jpg) para inserir no PowerPoint."
            img_fp = Path(img_raw).expanduser()
            if not img_fp.is_file():
                return f"Imagem não encontrada: {img_fp}"
            prs = Presentation(str(fp)) if fp.is_file() else Presentation()
            sl_img = prs.slides.add_slide(prs.slide_layouts[5])
            sl_img.background.fill.solid()
            sl_img.background.fill.fore_color.rgb = RGBColor(10, 18, 32)
            if sl_img.shapes.title:
                sl_img.shapes.title.text = str(p.get("title") or img_fp.stem)
                for run in sl_img.shapes.title.text_frame.paragraphs[0].runs:
                    run.font.color.rgb = RGBColor(0, 255, 136)
                    run.font.bold = True
            sl_img.shapes.add_picture(str(img_fp), Inches(1.2), Inches(1.6), width=Inches(7.5))
            prs.save(str(fp))
            _maybe_open(fp, open_after)
            rlog.log_event("office", f"add_pptx_image -> {fp.name} img={img_fp.name}")
            return f"Imagem '{img_fp.name}' inserida com sucesso em {fp} ({len(prs.slides)} slide(s))."

        if act == "read_pptx":
            from pptx import Presentation
            fp = _resolve(p.get("file_path"), ".pptx")
            if not fp.is_file():
                return f"Apresentação PowerPoint não encontrada: {fp}"
            prs = Presentation(str(fp))
            out_lines = []
            for idx, sl in enumerate(prs.slides, start=1):
                txts = [sh.text.strip() for sh in sl.shapes if getattr(sh, "has_text_frame", False) and sh.text.strip()]
                out_lines.append(f"[Slide {idx}] " + " | ".join(txts))
            return f"PowerPoint {fp.name} ({len(prs.slides)} slides):\n" + "\n".join(out_lines)[:1800]

        if act == "read_pdf":
            fp = _resolve(p.get("file_path"), ".pdf")
            if not fp.is_file():
                return f"Arquivo PDF não encontrado: {fp}"
            pages = []
            total_pages = 0
            try:
                from pypdf import PdfReader  # type: ignore
                reader = PdfReader(str(fp))
                total_pages = len(reader.pages)
                for idx, page in enumerate(reader.pages[:15], 1):
                    txt = (page.extract_text() or "").strip()
                    if txt:
                        pages.append(f"[Pág {idx}] {txt}")
            except ImportError:
                try:
                    import pdfplumber  # type: ignore
                    with pdfplumber.open(str(fp)) as pdf:
                        total_pages = len(pdf.pages)
                        for idx, page in enumerate(pdf.pages[:15], 1):
                            txt = (page.extract_text() or "").strip()
                            if txt:
                                pages.append(f"[Pág {idx}] {txt}")
                except ImportError:
                    return "Leitura de PDF requer instalar 'pypdf' ou 'pdfplumber'."
            return f"PDF {fp.name} ({total_pages} páginas):\n" + "\n\n".join(pages)[:1800]

        if act == "merge_pdfs":
            try:
                from pypdf import PdfWriter  # type: ignore
            except ImportError:
                return "Mesclagem de PDF requer instalar 'pypdf'."
            files_list = json.loads(str(p.get("files_json") or "[]"))
            if not isinstance(files_list, list) or len(files_list) < 2:
                return "Informe pelo menos 2 PDFs em 'files_json'."
            out_fp = _resolve(p.get("file_path"), ".pdf", "mesclado_jarvis")
            writer = PdfWriter()
            count = 0
            for item in files_list:
                ip = _resolve(str(item), ".pdf")
                if ip.is_file():
                    writer.append(str(ip))
                    count += 1
            if count < 2:
                return "Menos de 2 arquivos PDF válidos encontrados para mesclar."
            with open(out_fp, "wb") as fh:
                writer.write(fh)
            return f"{count} PDFs mesclados em {out_fp} ({out_fp.stat().st_size} bytes)."

        return f"Ação Office desconhecida: {act}"
    except Exception as exc:
        rlog.log_exception("office", f"action={act} failed", exc)
        return f"Erro no Pacote Office ({act}): {type(exc).__name__}: {exc}"
