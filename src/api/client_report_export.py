"""Authenticated report attachments. No credential or amount in download URLs."""
from typing import Literal
from fastapi import APIRouter, Query, Request, Response
from src.api.app import ERROR_RESPONSES
from src.api.errors import not_found, validation
from src.api.s11_schemas import S11HouseholdReportData
from src.api.serialization import serialize
from src.application.services.client_report_export import ClientReportExportService

router = APIRouter(tags=['Shared report export'])

@router.get('/client/reports/household/download', response_class=Response,
    responses={200: {'description': 'Exact bounded S11 report; Decimal amounts remain strings. CSV uses UTF-8 BOM and formula-safe cells.',
        'content': {'application/json': {'schema': {'type': 'string', 'format': 'binary'}},
                    'text/csv': {'schema': {'type': 'string', 'format': 'binary'}}}}})
def download(request: Request, economic_as_of: str = Query(...),
             knowledge_as_of: str | None = None, format: Literal['json', 'csv'] = 'json'):
    try:
        report = request.app.state.client_report_export.report(identity=getattr(request.state, 'identity', None),
            economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of)
        # Reuse the formal S11 response contract, not another report/truth model.
        report = S11HouseholdReportData.model_validate(serialize(report)).model_dump(mode='json')
        body = ClientReportExportService.encode(report, format)
    except LookupError as exc:
        raise not_found('household report unavailable') from exc
    except ValueError as exc:
        raise validation('report cutoff or source evidence is invalid') from exc
    return Response(body, media_type='application/json' if format == 'json' else 'text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="pwos-household-report.{format}"',
                 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

def attach_report_export_operations(app):
    app.state.client_report_export = ClientReportExportService(app.state.service.db, getattr(app.state, 's11_service', None))
    app.include_router(router, responses=ERROR_RESPONSES)
