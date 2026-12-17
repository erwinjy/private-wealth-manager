"""Read-only serialization of the existing S11 household report."""
import csv
import io
import json
import re
from src.application.services.client_accounts import ClientAccountsService
from src.application.services.client_first_member import ClientFirstMemberService
from src.application.services.s11_services import S11ApplicationService


def safe_cell(value):
    """Protect spreadsheet formula evaluation, retaining exact signed decimals."""
    if value is None: return 'UNKNOWN'
    if isinstance(value, (dict, list)): value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = str(value)
    if re.fullmatch(r'-?\d+(\.\d+)?', text): return text
    if text.lstrip().startswith(('=', '+', '-', '@')) or text.startswith(('\t', '\r', '\n')):
        return "'" + text
    return text


class ClientReportExportService:
    def __init__(self, db, service=None):
        self.db = db
        self.service = service or S11ApplicationService(db)

    def report(self, *, identity, economic_as_of, knowledge_as_of=None):
        identity = ClientAccountsService.identity(identity)
        with self.db.session() as session:
            ClientFirstMemberService.binding(session, identity)
        return self.service.household_report(scope=identity['financial_scope'],
            economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of)

    @staticmethod
    def encode(report, format):
        if format == 'json':
            return json.dumps({'data': report}, ensure_ascii=False, sort_keys=True,
                              separators=(',', ':'), allow_nan=False).encode('utf-8')
        if format != 'csv': raise ValueError('unsupported report format')
        stream = io.StringIO(newline='')
        writer = csv.writer(stream)
        writer.writerow(['field', 'value'])
        # The same bounded server report, including pagination/gaps/provenance;
        # no client aggregation and no misleading "full transaction export".
        for key, value in sorted(report.items()): writer.writerow([safe_cell(key), safe_cell(value)])
        return ('\ufeff' + stream.getvalue()).encode('utf-8')
