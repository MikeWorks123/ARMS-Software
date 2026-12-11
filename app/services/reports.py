
from io import BytesIO
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from app.models import ServiceRequest
from app.services.custom_fields import export_values


def export_requests(query=None, custom_columns=()):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Company Requests"

    headers = [
        "Reference No",
        "Request Type",
        "Title",
        "Requester",
        "Department",
        "Status",
        "Priority",
        "Created At"
    ]

    headers.extend(column.label for column in custom_columns)
    header_cells = [WriteOnlyCell(sheet, value) for value in headers]
    for cell in header_cells:
        cell.data_type = 's'
    sheet.append(header_cells)

    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill(
            "solid", fgColor="1D4ED8"
        )

    if query is None:
        query = ServiceRequest.query.order_by(ServiceRequest.created_at.desc())
    def request_row(item):
        return (
            item.reference_no,
            item.request_type,
            item.title,
            item.requester.name,
            item.department.name if item.department else None,
            item.status,
            item.priority,
            item.created_at.replace(tzinfo=None) if item.created_at else None,
        )

    rows = ((item, request_row(item)) for item in query.yield_per(150))
    for values in export_values('requests', rows, custom_columns):
        cells = [WriteOnlyCell(sheet, value) for value in values]
        for cell in cells:
            if isinstance(cell.value, str):
                cell.data_type = "s"
        sheet.append(cells)

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions

    for column in sheet.columns:
        width = max(
            len(str(cell.value or "")) for cell in column
        )
        sheet.column_dimensions[
            column[0].column_letter
        ].width = min(width + 3, 35)

    output = BytesIO()
    workbook.save(output)
    output.seek(0)

    return output
